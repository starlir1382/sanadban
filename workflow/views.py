from .stages import STAGE_TO_SLOTS

from django.views.decorators.http import require_POST

from .excel_hub_views import (

    

    excel_hub_view,



    download_excel_template_view,



    process_stage_signatures_excel_view,



    process_commission_excel_view,



    process_swap_spouse_excel_view,



    swap_applicant_spouse_view,



    batch_sign_dossiers_view,



    excel_export_dashboard_view,



    reorder_attachments_view,



    edit_attachment_image_view,



)



from .land_rates_views import (

    land_rates_admin_view,

    land_rates_update_api,

    land_rates_upload_excel_api,

    land_rates_export_excel,

    land_rates_bulk_apply_api,

    calculate_land_rates_api,

    villa_rates_update_api,

    villa_rates_upload_excel_api,

    villa_rates_export_excel,

    villa_rates_bulk_apply_api,

)



import hashlib



import hmac



import json



import logging



import os



import re



from django.shortcuts import render, get_object_or_404, redirect



from django.http import JsonResponse, HttpResponseBadRequest, HttpResponse, FileResponse, Http404

from django.urls import reverse







logger = logging.getLogger(__name__)



def to_jalali_str(dt, fmt="%Y/%m/%d %H:%M:%S"):

    """Converts any datetime/date to Tehran Jalali string."""

    if not dt:

        return ""

    try:

        import jdatetime

        from django.utils import timezone

        import datetime

        if isinstance(dt, str):

            dt_s = dt.strip()

            if dt_s.startswith("13") or dt_s.startswith("14"):

                return dt_s

            try:

                dt = datetime.datetime.fromisoformat(dt_s.replace("Z", "+00:00"))

            except Exception:

                return dt_s

        if isinstance(dt, datetime.datetime):

            if timezone.is_aware(dt):

                dt = timezone.localtime(dt)

            return jdatetime.datetime.fromgregorian(datetime=dt).strftime(fmt)

        elif isinstance(dt, datetime.date):

            return jdatetime.date.fromgregorian(date=dt).strftime(fmt)

        return str(dt)

    except Exception:

        return dt.strftime(fmt) if hasattr(dt, 'strftime') else str(dt)



from django.db import transaction, models



from django.contrib import messages



from django.contrib.auth import authenticate, login, logout, update_session_auth_hash



from django.contrib.auth.decorators import login_required



from django.contrib.auth.models import User



from django.utils import timezone



from django.conf import settings



from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie, csrf_protect



from django.views.decorators.cache import never_cache



from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger



from .field_permissions import (



    FIELD_STAGE_MAP,



    SLOT_TO_STAGES,



    SLOT_TITLES,



    STAGE_TO_DEFAULT_SLOT,



    get_user_allowed_stages_set,



    can_user_edit_field,



    can_user_manage_stage17_18_tracking,



    can_user_view_approved_checks,



    can_user_upload_signature,



    filter_allowed_updates,



)

from .project_catalog import (

    get_projects_catalog_payload,

    validate_catalog_updates,

)



from .models import DossierSignature



from .models import HousingDossier, ProjectBankMapping, PreSelectedUnit, DossierAttachment, WorkflowSignatureLog, DossierFieldChangeLog, Site, Project, UserProfile, DossierCheck, BankLetter, is_villa_construction







ARCHIVAL_SLOTS = [



    "brokerage", "national_housing", "bank_facility", "decile_facility",



    "contractor_settlement", "applicant_settlement", "other_facilities",



    "legal", "form_j", "evaluation", "technical", "real_estate", "land_bank", "revenue",



]





def _is_attachment_uploader(user, attachment):

    """Return True only when user matches the original uploader of attachment."""

    if not user or not user.is_authenticated or attachment is None:

        return False

    if attachment.uploaded_by_user_id is not None:

        return attachment.uploaded_by_user_id == user.id

    stored_uploader = (attachment.uploaded_by or "").strip()

    if not stored_uploader:

        return False

    profile = getattr(user, "profile", None)

    user_identifiers = {

        s.strip()

        for s in (

            getattr(profile, "full_name", "") or "",

            user.get_full_name() or "",

            user.username or "",

        )

        if s and s.strip()

    }

    return stored_uploader in user_identifiers





def _can_user_delete_attachment(user, dossier, attachment):

    """Return True if user can action the dossier and originally uploaded attachment."""

    if not user or not user.is_authenticated or not dossier or dossier.is_locked:

        return False

    profile = getattr(user, "profile", None)

    if profile and getattr(profile, "is_readonly", False):

        return False

    is_s1718_check_access = (

        can_user_manage_stage17_18_tracking(user)

        and getattr(attachment, "doc_type", "") in ("LOAN_CHECK", "PREP_CHECK", "CHECK_RECEIPT")

    )

    user_can_action = (

        user.is_superuser

        or (profile and profile.is_housing_chief)

        or (profile and profile.can_action_stage(dossier.current_stage))

        or is_s1718_check_access

    )

    if not user_can_action:

        return False

    return _is_attachment_uploader(user, attachment)





def _serialize_dossier_attachment(

    att,

    *,

    user=None,

    dossier=None,

    upload_date=None,

    immutable=True,

    include_extended=False,

):

    """Serialize a DossierAttachment for album, check-scan, and upload JSON payloads."""

    target_dossier = dossier or att.dossier

    if upload_date is None:

        upload_date = to_jalali_str(att.uploaded_at, "%Y/%m/%d") if att.uploaded_at else ""

    payload = {

        "id": att.id,

        "stage": att.stage,

        "type": att.doc_type,

        "doc_type": att.doc_type,

        "title": att.title,

        "fileName": att.file_name,

        "uploader": att.uploaded_by,

        "uploadDate": upload_date,

        "sha256": att.file_sha256,

        "preview_url": att.preview_url,

        "immutable": immutable,

        "can_delete": _can_user_delete_attachment(user, target_dossier, att) if user else False,

    }

    if include_extended:

        payload["file_name"] = att.file_name

        payload["uploaded_by"] = att.uploaded_by

        payload["file_sha256"] = att.file_sha256

    return payload



DOSSIER_FIELD_LABELS = {



    "full_name": "نام و نام خانوادگی متقاضی",



    "father_name": "نام پدر متقاضی",



    "national_id": "کد ملی متقاضی",



    "birth_date": "تاریخ تولد متقاضی",



    "applicant_phone": "شماره تماس متقاضی",



    "selection_rank": "رتبه انتخاب واحد",



    "form_j_questionnaire_number": "شماره پرسش نامه / رسمی فرم ج",



    "form_j_number": "شماره رسمی / پرسش نامه فرم ج",



    "computer_code": "کد کامپیوتری",



    "applicant_form_j_status": "وضعیت استعلام فرم ج متقاضی",



    "applicant_form_j_directorate_status": "استعلام اداره کل متقاضی",



    "applicant_form_j_red_description": "علت و توضیحات کد قرمز متقاضی",



    "spouse_full_name": "نام و نام خانوادگی همسر",



    "spouse_father_name": "نام پدر همسر",



    "spouse_national_id": "کد ملی همسر",



    "spouse_birth_date": "تاریخ تولد همسر",



    "spouse_id_number": "شماره شناسنامه همسر",



    "spouse_birth_place": "محل صدور / تولد همسر",



    "spouse_form_j_status": "وضعیت فرم ج همسر",



    "spouse_form_j_directorate_status": "استعلام اداره کل همسر",



    "spouse_form_j_red_description": "علت و توضیحات کد قرمز همسر",



    "applicant_id_number": "شماره شناسنامه متقاضی",



    "applicant_id_serial": "سریال شناسنامه متقاضی",



    "applicant_birth_place": "محل صدور شناسنامه متقاضی",



    "applicant_address": "آدرس محل سکونت متقاضی",



    "applicant_postal_code": "کد پستی متقاضی",



    "applicant_landline_phone": "تلفن ثابت متقاضی",



    "spouse_id_serial": "سریال شناسنامه همسر",



    "renovation_code": "کد نوسازی (شهرداری)",



    "first_name": "نام متقاضی",



    "last_name": "نام خانوادگی متقاضی",



    "spouse_first_name": "نام همسر",



    "spouse_last_name": "نام خانوادگی همسر",



    "bank_branch": "شعبه بانک متقاضی",



    "project_code": "کد پروژه",



    "bank_name": "نام بانک متقاضی",



    "marital_status": "وضعیت تاهل",



    "is_married_confirmed": "احراز زوجیت و تایید تاهل",



    "decile": "دهک درآمدی",



    "site": "نام سایت",



    "project": "نام پروژه",



    "construction_type": "نوع ساخت",



    "block_name": "نام بلوک",



    "block_code": "کد بلوک",



    "floor_number": "شماره طبقه",



    "unit_number": "شماره واحد",



    "unit_code": "کد واحد",



    "bedroom_count": "تعداد خواب",



    "unit_direction": "جهت واحد",



    "net_unit_area": "متراژ مفید واحد (م²)",



    "common_area": "متراژ مشاعات (م²)",



    "total_area": "جمع کل متراژ واحد (م²)",



    "unit_area": "مساحت واحد (م²)",



    "storage_number": "شماره انباری",



    "storage_area": "مساحت انباری (م²)",



    "parking_number": "شماره پارکینگ",



    "parking_area": "مساحت پارکینگ (م²)",





    "registration_section": "بخش ثبتی",



    "main_plaque": "پلاک اصلی",



    "separated_plaque": "پلاک مفروز",



    "sub_plaque": "فرعی از",



    "plot_number": "شماره قطعه",



    "base_cost_without_loan": "قیمت پایه بدون وام بانکی (ریال)",



    "bank_loan_amount": "مبلغ تسهیلات وام بانکی (ریال)",



    "fund_loan_amount": "مبلغ وام صندوق (ریال)",



    "contractor_letter_amount": "مبلغ نامه پیمانکار (ریال)",



    "decile_loan_amount": "مبلغ وام دهک (ریال)",



    "applicant_equity": "آورده نقدی متقاضی (ریال)",



    "is_sms_sent": "وضعیت ارسال پیامک",



    "is_equity_funded": "تأیید تأمین آورده نقدی",



    "bank_letter_number": "شماره نامه بانک",



    "bank_letter_date": "تاریخ نامه بانک",



    "is_added_to_bank_shipment_list": "اضافه کردن به لیست ارسالی‌ها به بانک",



    "is_sent_to_bank": "ارسال شده به بانک",



    "bank_sent_date": "تاریخ ارسال به بانک",



    "bank_sent_letter_number": "شماره نامه ارسال به بانک",



    "total_land_share": "جمع کل قدرالسهم (م²)",



    "past_years_rent": "اجاره سنوات تا پایان سال جاری (ریال)",



    "current_year_rent": "اجاره سال جاری (ریال)",



    "land_lease_year": "سال اجاره عرصه",



    "preparation_cost": "مبلغ آماده سازی (ریال)",



    "cash_preparation_amount": "مبلغ نقدی آماده سازی (۲۰٪ نقد - ریال)",



    "non_cash_preparation_amount": "مبلغ غیرنقدی آماده سازی (۸۰٪ اقساط - ریال)",



    "is_cash_rent_confirmed": "تایید مبلغ نقدی اجاره",

    "cash_rent_confirmed_by": "تاییدکننده وصول نقدی اجاره",

    "cash_rent_confirmed_at": "زمان تایید وصول نقدی اجاره",



    "is_decile_loan_confirmed": "تایید چک‌های وام دهک",

    "loan_checks_confirmed_by": "تاییدکننده چک‌های وام دهک",

    "loan_checks_confirmed_at": "زمان تایید چک‌های وام دهک",



    "decile_loan_bank": "بانک عامل وام دهک",



    "decile_bank_letter_number": "شماره نامه بانک دهک",



    "decile_bank_letter_date": "تاریخ نامه بانک دهک (شمسی)",



    "supported_institution": "نهاد تحت حمایت متقاضی",



    "check_count": "تعداد چک‌های تسهیلات دهک",



    "check_amount": "مبلغ هر فقره چک تسهیلات (ریال)",



    "last_check_amount": "مبلغ چک آخر تسهیلات (ریال)",



    "total_check_amount": "مجموع کل مبالغ چک‌های تسهیلات (ریال)",



    "check_service_fee": "کارمزد خدمات چک (ریال)",



    "commitment_number": "شماره تعهدنامه چک",



    "commitment_date": "تاریخ تعهدنامه چک",
    "loan_has_promissory_note": "دریافت سفته به جای چک (تسهیلات)",
    "loan_promissory_number": "شماره سفته تسهیلات",
    "loan_promissory_amount": "مبلغ سفته تسهیلات (ریال)",
    "loan_promissory_date": "تاریخ سفته تسهیلات (شمسی)",
    "loan_has_commitment_letter": "اخذ تعهدنامه اقساط تسهیلات",
    "prep_has_promissory_note": "دریافت سفته به جای چک (آماده‌سازی)",
    "prep_promissory_number": "شماره سفته آماده‌سازی",
    "prep_promissory_amount": "مبلغ سفته آماده‌سازی (ریال)",
    "prep_promissory_date": "تاریخ سفته آماده‌سازی (شمسی)",
    "prep_commitment_number": "شماره تعهدنامه آماده‌سازی",
    "prep_commitment_date": "تاریخ تعهدنامه آماده‌سازی (شمسی)",
    "prep_has_commitment_letter": "اخذ تعهدنامه اقساط آماده‌سازی",



    "tenant_price": "مبلغ پرداختی اجاره عرصه (ریال)",



    "tenant_code": "کد رهگیری فیش اجاره عرصه",



    "prepayment_code": "کد رهگیری فیش پیش‌پرداخت آماده‌سازی",



    "preparation_service_fee": "کارمزد خدمات آماده‌سازی (ریال)",



    "preparation_check_count": "تعداد چک‌های اقساط آماده‌سازی",



    "total_preparation_check_amount": "مجموع مبلغ چک‌های آماده‌سازی (ریال)",



    "is_preparation_checks_confirmed": "تایید چک‌های اقساط آماده‌سازی",

    "prep_checks_confirmed_by": "تاییدکننده چک‌های اقساط آماده‌سازی",

    "prep_checks_confirmed_at": "زمان تایید چک‌های اقساط آماده‌سازی",



    "rah_letter": "شماره نامه راه و شهرسازی",



    "rah_letter_date": "تاریخ نامه راه و شهرسازی",



    "deed_number": "شماره سند عرصه",



    "deed_date": "تاریخ سند عرصه (شمسی)",



    "is_land_deed_confirmed": "تایید سند مالکیت عرصه",



    "notary_office_number": "شماره دفترخانه اسناد رسمی",



    "notary_letter_number": "شماره نامه معرفی به محضر",



    "notary_letter_date": "تاریخ نامه معرفی به محضر (شمسی)",



    "lease_contract_number": "شماره سند قرارداد اجاره",



    "lease_contract_date": "تاریخ سند قرارداد اجاره (شمسی)",



    "visit_date": "تاریخ مراجعه متقاضی (شمسی)",

    "visited_by": "ثبت‌کننده مراجعه",

    "visited_at": "زمان ثبت مراجعه",

    "loan_visit_date": "تاریخ مراجعه مرحله ۱۷ - تسهیلات چک (شمسی)",

    "loan_visited_by": "ثبت‌کننده مراجعه مرحله ۱۷",

    "loan_visited_at": "زمان ثبت مراجعه مرحله ۱۷",



    "loan_processed_at": "زمان ثبت اولیه وام دهک",

    "prep_visit_date": "تاریخ مراجعه مرحله ۱۸ - آماده‌سازی (شمسی)",

    "prep_visited_by": "ثبت‌کننده مراجعه مرحله ۱۸",

    "prep_visited_at": "زمان ثبت مراجعه مرحله ۱۸",



    "prep_processed_at": "زمان ثبت اولیه آماده‌سازی",

    "is_loan_sent_to_directorate": "وضعیت ارسال تسهیلات چک به راه و شهرسازی",

    "loan_directorate_sent_date": "تاریخ ارسال تسهیلات چک به راه و شهرسازی (شمسی)",

    "loan_directorate_sent_by": "ثبت‌کننده ارسال تسهیلات چک",

    "loan_directorate_sent_at": "زمان ارسال تسهیلات چک",

    "is_prep_sent_to_directorate": "وضعیت ارسال آماده‌سازی به راه و شهرسازی",

    "prep_directorate_sent_date": "تاریخ ارسال آماده‌سازی به راه و شهرسازی (شمسی)",

    "prep_directorate_sent_by": "ثبت‌کننده ارسال آماده‌سازی",

    "prep_directorate_sent_at": "زمان ارسال آماده‌سازی",



}







def normalize_digits(text: str, to_type="ascii") -> str:



    """Converts numerals between Persian/Arabic and ASCII digits, and normalizes Arabic Yeh/Kaf."""



    if not text:



        return ""



    persian_digits = "۰۱۲۳۴۵۶۷۸۹"



    arabic_digits = "٠١٢٣٤٥٦٧٨٩"



    ascii_digits = "0123456789"



    if to_type == "ascii":



        trans = str.maketrans(persian_digits + arabic_digits + "ييكك", ascii_digits + ascii_digits + "یییک")



    else:



        trans = str.maketrans(ascii_digits + "ييكك", persian_digits + "یییک")



    return text.translate(trans)







def get_token_search_condition(token: str):



    """Builds a comprehensive Q-filter for a search token matching any dossier field."""



    clean = token.replace("#", "").replace(",", "").replace("،", "").strip()



    if not clean:



        return models.Q()



    



    t_ascii = normalize_digits(clean, "ascii")



    t_fa = normalize_digits(clean, "persian")



    



    # Check if token matches any stage by number, title, or role



    matched_stages = set()



    for stg_num, (unit, role, title) in HousingDossier.STAGE_ROLES.items():



        stg_str = str(stg_num)



        stg_fa = normalize_digits(stg_str, "persian")



        if t_ascii == stg_str or clean == stg_fa or f"مرحله {stg_str}" in t_ascii or f"مرحله {stg_fa}" in clean:



            matched_stages.add(stg_num)



        if any(w in title.lower() or w in role.lower() or w in unit.lower() for w in [clean.lower(), t_ascii.lower()] if len(w) >= 2):



            matched_stages.add(stg_num)



            



    cond = models.Q()



    for term in {clean, t_ascii, t_fa}:



        if not term:



            continue



        cond |= (



            models.Q(national_id__icontains=term) |



            models.Q(archive_number__icontains=term) |



            models.Q(full_name__icontains=term) |



            models.Q(father_name__icontains=term) |



            models.Q(spouse_full_name__icontains=term) |



            models.Q(spouse_national_id__icontains=term) |



            models.Q(project__icontains=term) |



            models.Q(site__icontains=term) |



            models.Q(block_name__icontains=term) |



            models.Q(bank_letter_number__icontains=term) |



            models.Q(decile_bank_letter_number__icontains=term) |



            models.Q(notary_letter_number__icontains=term) |







            models.Q(registration_section__icontains=term) |
            models.Q(applicant_phone__icontains=term) |
            models.Q(bank_name__icontains=term) |
            models.Q(main_plaque__icontains=term) |
            models.Q(block_code__icontains=term) |
            models.Q(unit_number__icontains=term) |
            models.Q(notary_office_number__icontains=term)



        )



    



    digits = re.sub(r"\D", "", t_ascii)



    if digits:

        if len(digits) <= 10:

            cond |= models.Q(national_id__icontains=digits.zfill(10)) | models.Q(spouse_national_id__icontains=digits.zfill(10))

            if digits.lstrip("0"):

                cond |= models.Q(national_id__icontains=digits.lstrip("0")) | models.Q(spouse_national_id__icontains=digits.lstrip("0"))



        num = int(digits)



        cond |= models.Q(archive_number=num)



        if 1 <= num <= 22:



            cond |= models.Q(current_stage=num)



        



    if matched_stages:
        cond |= models.Q(current_stage__in=matched_stages)

    if len(clean) >= 2:
        from workflow.models import DirectorateShipment
        shipment_ids = list(
            DirectorateShipment.objects.filter(shipment_code__icontains=clean).values_list('id', flat=True)[:50]
        )
        if shipment_ids:
            cond |= models.Q(loan_directorate_shipment_id__in=shipment_ids) | models.Q(prep_directorate_shipment_id__in=shipment_ids)

    return cond







def _fmt_jalali_date_short(val) -> str:

    if not val:

        return ""

    try:

        import datetime

        import jdatetime

        if isinstance(val, datetime.datetime):

            if timezone.is_aware(val):

                val = timezone.localtime(val)

            return jdatetime.datetime.fromgregorian(datetime=val).strftime("%Y/%m/%d")

        if isinstance(val, datetime.date):

            return jdatetime.date.fromgregorian(date=val).strftime("%Y/%m/%d")

    except Exception:

        pass

    s = str(val).strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))

    m = re.search(r"(\d{4}/\d{1,2}/\d{1,2})", s)

    if m:

        return m.group(1)

    return s.split()[0] if s else ""





def _attach_dossier_list_extras(dossiers) -> None:

    dossier_list = list(dossiers)

    if not dossier_list:

        return



    ids = [d.id for d in dossier_list]

    _fa_to_en = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")



    # Batch-fetch Stage 17 / 18 signatures from DossierSignature (1 query)

    sig_slots_by_dossier = {}

    for row in DossierSignature.objects.filter(

        dossier_id__in=ids,

        slot_key__in=["decile_facility", "revenue"],

    ).values("dossier_id", "slot_key", "signer_name", "signed_date"):

        has_sig = bool((row.get("signer_name") or "").strip() or (row.get("signed_date") or "").strip())

        if has_sig:

            sig_slots_by_dossier.setdefault(row["dossier_id"], {})[row["slot_key"]] = _fmt_jalali_date_short(row.get("signed_date"))



    # Batch-fetch latest WorkflowSignatureLog timestamp for stage entry date (1 query)
    latest_logs_by_dossier = {}
    for row in WorkflowSignatureLog.objects.filter(
        dossier_id__in=ids,
    ).order_by("dossier_id", "-timestamp").values("dossier_id", "timestamp"):
        did = row["dossier_id"]
        if did not in latest_logs_by_dossier:
            latest_logs_by_dossier[did] = row["timestamp"]

    # Batch-fetch WorkflowSignatureLog for active stage sign dates accounting for returns (1 query)

    sign_dates_by_dossier = {}

    for log in WorkflowSignatureLog.objects.filter(

        dossier_id__in=ids,

        action__in=["SIGN", "APPROVE", "SIGN_EXCEL", "RETURN"],

    ).values("dossier_id", "action", "from_stage", "to_stage", "action_label", "timestamp").order_by("timestamp", "id"):

        did = log["dossier_id"]

        d_map = sign_dates_by_dossier.setdefault(did, {})

        if log["action"] in ("SIGN", "APPROVE", "SIGN_EXCEL"):

            src = (log.get("from_stage") or "").translate(_fa_to_en)

            m = re.search(r"مرحله\s*(\d+)", src)

            if not m:

                lbl = (log.get("action_label") or "").translate(_fa_to_en)

                if "مرحله" in lbl:

                    m = re.search(r"مرحله\s*(\d+)", lbl)

            if m:

                try:

                    stg = int(m.group(1))

                    if stg in (17, 18):

                        d_map[stg] = _fmt_jalali_date_short(log.get("timestamp"))

                except ValueError:

                    pass

        elif log["action"] == "RETURN":

            dst = (log.get("to_stage") or "").translate(_fa_to_en)

            m = re.search(r"مرحله\s*(\d+)", dst)

            if m:

                try:

                    target_stg = int(m.group(1))

                    for s in list(d_map.keys()):

                        if s >= target_stg:

                            del d_map[s]

                except ValueError:

                    pass



    for d in dossier_list:
        latest_dt = latest_logs_by_dossier.get(d.id) or d.updated_at or d.created_at
        d._cached_stage_entry_date = _fmt_jalali_date_short(latest_dt) if latest_dt else ""

        stg_dates = sign_dates_by_dossier.get(d.id, {})

        slots = sig_slots_by_dossier.get(d.id, {})



        bank_code = (d.bank_letter_number or d.bank_sent_letter_number or "").strip()

        bank_date = _fmt_jalali_date_short(d.bank_letter_date or d.bank_sent_date or "") if bank_code else ""

        d.list_bank_letter_code = bank_code

        d.list_bank_letter_date = bank_date



        decile_confirmed_dt = _fmt_jalali_date_short(d.loan_checks_confirmed_at)

        decile_signed = (17 in stg_dates) or ("decile_facility" in slots)

        d.list_decile_paid = bool(d.is_decile_loan_confirmed or decile_signed)

        d.list_decile_paid_date = (

            decile_confirmed_dt or stg_dates.get(17, "") or slots.get("decile_facility", "")

            if d.list_decile_paid else ""

        )



        prep_confirmed_dt = _fmt_jalali_date_short(d.prep_checks_confirmed_at)

        prep_signed = (18 in stg_dates) or ("revenue" in slots)

        d.list_prep_paid = bool(d.is_preparation_checks_confirmed or prep_signed)

        d.list_prep_paid_date = (

            prep_confirmed_dt or stg_dates.get(18, "") or slots.get("revenue", "")

            if d.list_prep_paid else ""

        )



        notary_code = (getattr(d, "notary_letter_number", "") or "").strip()

        notary_raw_date = (
            (getattr(d, "notary_letter_date", "") or "").strip()
            or stg_dates.get(20, "")
            or (d.stage_entry_date_jalali if getattr(d, "current_stage", 0) == 20 else "")
            or ""
        )
        notary_date = _fmt_jalali_date_short(notary_raw_date) if notary_raw_date else ""

        d.list_notary_letter_code = notary_code

        d.list_notary_letter_date = notary_date

        d.list_notary_office_number = getattr(d, "clean_notary_office_number", "") or getattr(d, "notary_office_number", "")





@login_required(login_url='login')



@ensure_csrf_cookie

def dossier_list_view(request):



    """



    Dashboard list view showing housing dossiers with strict role-based stage visibility.



    - Regular experts ONLY see dossiers stuck at their assigned stage(s).



    - Admins, superusers, and Housing Chief see ALL dossiers across the 21-stage pipeline and where each dossier is stuck.



    """



    filter_session_key = "dossier_list_filters"

    explicit_filter_params = ("q", "stage", "status", "sort", "tab", "ajax")



    if request.GET.get("clear_filters") == "1":

        request.session.pop(filter_session_key, None)

        if request.GET.get("ajax") == "1":

            query = ""

            stage_filter = ""

            status_filter = ""

            sort = "stage_asc"
            tab_filter = ""

        else:

            return redirect("dossier_list")

    elif any(param in request.GET for param in explicit_filter_params):

        query = request.GET.get("q", "").strip()

        stage_filter = request.GET.get("stage", "").strip()

        status_filter = request.GET.get("status", "").strip()

        sort = request.GET.get("sort", "stage_asc").strip() or "stage_asc"
        tab_filter = request.GET.get("tab", "").strip()

        saved_filters = {}

        if query:

            saved_filters["q"] = query

        if stage_filter != "":

            saved_filters["stage"] = stage_filter

        if status_filter:

            saved_filters["status"] = status_filter

        if sort != "stage_asc":

            saved_filters["sort"] = sort

        if tab_filter:

            saved_filters["tab"] = tab_filter

        if saved_filters:

            request.session[filter_session_key] = saved_filters

        else:

            request.session.pop(filter_session_key, None)

    else:

        saved_filters = request.session.get(filter_session_key) or {}

        query = str(saved_filters.get("q", "")).strip()

        stage_filter = str(saved_filters.get("stage", "")).strip()

        status_filter = str(saved_filters.get("status", "")).strip()

        sort = str(saved_filters.get("sort", "stage_asc")).strip() or "stage_asc"
        tab_filter = str(saved_filters.get("tab", "")).strip()



    has_active_filters = bool(query or stage_filter != "" or status_filter or sort != "stage_asc")



    profile = getattr(request.user, 'profile', None)



    is_super = request.user.is_superuser



    is_staff = request.user.is_staff



    is_chief = bool(profile and profile.is_housing_chief)



    is_system = bool(profile and profile.organization == 'system')



    is_all_stages = bool(profile and profile.allowed_stages == 'all')

    is_check_admin = bool(profile and getattr(profile, 'is_check_admin', False))

    is_readonly = bool(profile and getattr(profile, 'is_readonly', False))



    is_full_admin = is_super or is_staff or is_chief or is_system or is_all_stages or is_readonly



    user_allowed_stages = []

    if not is_full_admin:

        if profile and profile.allowed_stages:

            user_allowed_stages = [int(s.strip()) for s in profile.allowed_stages.split(',') if s.strip().isdigit()]



    can_manage_directorate_shipments = can_user_manage_stage17_18_tracking(request.user)

    can_view_approved_checks = can_user_view_approved_checks(request.user)

    is_stage17_18_user = (bool(set(user_allowed_stages) & {17, 18}) or can_manage_directorate_shipments) and not is_full_admin
    count_stage1718 = 0
    count_other = 0
    count_all = 0

    if is_stage17_18_user:
        if not tab_filter or tab_filter not in ("stage1718", "other", "all"):
            tab_filter = "stage1718"
        base_active_1718 = HousingDossier.objects.filter(is_locked=False).exclude(status__in=["REJECTED_RED", "DELETED"])
        count_stage1718 = base_active_1718.filter(current_stage__in=[17, 18]).count()
        count_all = base_active_1718.count()
        count_other = max(0, count_all - count_stage1718)

    _s1718_statuses = ('has_visit_date', 'has_loan_visit_date', 'has_prep_visit_date', 'loan_shipped', 'loan_not_shipped', 'prep_shipped', 'prep_not_shipped')

    if status_filter in _s1718_statuses and not can_manage_directorate_shipments:

        status_filter = ''

        has_active_filters = bool(query or stage_filter != "" or sort != "stage_asc")

    if status_filter == 'checks_ticked' and not can_view_approved_checks:

        status_filter = ''

        has_active_filters = bool(query or stage_filter != "" or sort != "stage_asc")



    dossiers = HousingDossier.objects.select_related("loan_directorate_shipment", "prep_directorate_shipment").all()



    # Stage restriction for regular experts (Stage 17 & 18 have NO stage-order restriction for authorized users)

    if not is_full_admin:

        if is_stage17_18_user:

            dossiers = dossiers.filter(is_locked=False).exclude(status__in=["REJECTED_RED", "DELETED"])
            if not query:
                if tab_filter == "stage1718":
                    dossiers = dossiers.filter(current_stage__in=[17, 18])
                elif tab_filter == "other":
                    dossiers = dossiers.exclude(current_stage__in=[17, 18])
                # elif tab_filter == "all": dossiers keeps all active dossiers

        elif can_manage_directorate_shipments:

            dossiers = dossiers.filter(is_locked=False).exclude(status__in=["REJECTED_RED", "DELETED"])

        elif status_filter == 'checks_ticked' and can_view_approved_checks:

            pass

        elif is_check_admin:

            check_stages = list(set(user_allowed_stages + [17, 18]))

            dossiers = dossiers.filter(current_stage__in=check_stages, is_locked=False).exclude(status__in=["REJECTED_RED", "DELETED"])

        else:

            dossiers = dossiers.filter(current_stage__in=user_allowed_stages, is_locked=False).exclude(status__in=["REJECTED_RED", "DELETED"])



    # Status Filters: Redirected Red Form J, Deleted Archive, Red Form J, Ticked Checks, or Stage Filters

    if status_filter == 'pending_red':

        # Specific place for Admin to see Red Form J dossiers redirected to it

        dossiers = dossiers.filter(status="REJECT_RED_PENDING")

    elif status_filter == 'deleted_all':

        # Specific place for Admin to see all dossiers deleted/disqualified from Form J or other reasons

        dossiers = dossiers.filter(status__in=["DELETED", "REJECTED_RED"])

    elif status_filter == 'deleted':

        dossiers = dossiers.filter(status="DELETED")

    elif status_filter == 'red_form_j' or stage_filter == 'red_form_j':

        red_cond = (

            models.Q(applicant_form_j_status__icontains="قرمز") |

            models.Q(spouse_form_j_status__icontains="قرمز") |

            models.Q(status__in=["REJECTED_RED", "REJECT_RED_PENDING"])

        )

        dossiers = dossiers.filter(red_cond)

    elif status_filter == 'checks_ticked':

        checks_cond = (

            (

                models.Q(is_cash_rent_confirmed=True) |

                models.Q(is_preparation_checks_confirmed=True) |

                models.Q(is_decile_loan_confirmed=True)

            ) &

            models.Q(is_locked=False) &

            ~models.Q(status__in=["REJECTED_RED", "DELETED"])

        )

        dossiers = dossiers.filter(checks_cond)

        if stage_filter != '':

            try:

                stg_val = int(stage_filter)

                dossiers = dossiers.filter(current_stage=stg_val)

            except ValueError:

                pass

    elif status_filter in _s1718_statuses:

        dossiers = dossiers.filter(is_locked=False).exclude(status__in=["REJECTED_RED", "DELETED"])

        if status_filter == 'has_loan_visit_date':

            dossiers = dossiers.filter(

                models.Q(loan_visit_date__gt="") | models.Q(visit_date__gt="")

            )

        elif status_filter == 'has_prep_visit_date':

            dossiers = dossiers.filter(prep_visit_date__gt="")

        elif status_filter == 'has_visit_date':

            dossiers = dossiers.filter(

                models.Q(loan_visit_date__gt="") | models.Q(prep_visit_date__gt="") | models.Q(visit_date__gt="")

            )

        elif status_filter == 'loan_shipped':

            dossiers = dossiers.filter(is_loan_sent_to_directorate=True)

        elif status_filter == 'loan_not_shipped':

            dossiers = dossiers.filter(current_stage__gte=17, is_loan_sent_to_directorate=False)

        elif status_filter == 'prep_shipped':

            dossiers = dossiers.filter(is_prep_sent_to_directorate=True)

        elif status_filter == 'prep_not_shipped':

            dossiers = dossiers.filter(current_stage__gte=17, is_prep_sent_to_directorate=False)

    else:

        if stage_filter != '':

            try:

                stg_val = int(stage_filter)

                if is_full_admin or can_manage_directorate_shipments or is_stage17_18_user or stg_val in user_allowed_stages:

                    dossiers = dossiers.filter(current_stage=stg_val)

                else:

                    dossiers = dossiers.none()

            except ValueError:

                pass



        # By default, exclude archived/deleted and rejected red dossiers from active workflow

        if not query and not status_filter:

            dossiers = dossiers.exclude(status__in=["REJECTED_RED", "DELETED"])



    comma_items = []

    if query:

        import re as _re_search

        raw_parts = [part.strip() for part in _re_search.split(r'[،,]', query) if part.strip()]

        comma_items = raw_parts

        if len(raw_parts) > 1:

            or_cond = models.Q()

            for part in raw_parts:

                part_tokens = [t for t in part.split() if t.strip() and t != "مرحله"]

                if not part_tokens:

                    continue

                part_cond = models.Q()

                for t in part_tokens:

                    part_cond &= get_token_search_condition(t)

                or_cond |= part_cond

            dossiers = dossiers.filter(or_cond).distinct()

        else:

            single_q = raw_parts[0] if raw_parts else query

            tokens = [t for t in single_q.split() if t.strip()]

            meaningful_tokens = [t for t in tokens if t != "مرحله"]



            if len(meaningful_tokens) > 1:

                token_cond = models.Q()

                for t in meaningful_tokens:

                    token_cond &= get_token_search_condition(t)

                combined = token_cond

            else:

                combined = get_token_search_condition(single_q)



            dossiers = dossiers.filter(combined).distinct()

    # Fast AJAX Early Exit for Search & Pagination (Bypasses heavy dashboard stats)
    if request.GET.get('ajax') == '1':
        if sort == 'stage_asc':
            dossiers = dossiers.order_by('current_stage', 'archive_number')
        elif sort == 'stage_desc':
            dossiers = dossiers.order_by('-current_stage', 'archive_number')
        elif sort == 'archive_asc':
            dossiers = dossiers.order_by('archive_number')
        elif sort == 'archive_desc':
            dossiers = dossiers.order_by('-archive_number')
        elif sort == 'name_asc':
            dossiers = dossiers.order_by('full_name')
        elif sort == 'date_desc':
            dossiers = dossiers.order_by('-updated_at')
        else:
            dossiers = dossiers.order_by('current_stage', 'archive_number')

        dossiers = dossiers.prefetch_related('check_items')
        per_page = max(50, len(comma_items) + 10) if len(comma_items) > 1 else 50
        paginator = Paginator(dossiers, per_page)
        page_number = request.GET.get('page', 1)
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)

        setattr(page_obj, 'count', paginator.count)
        _attach_dossier_list_extras(page_obj.object_list)

        from django.template.loader import render_to_string
        html = render_to_string(
            "dossiers/partials/table_rows.html",
            {
                "dossiers": page_obj,
                "can_manage_directorate_shipments": can_manage_directorate_shipments,
                "is_readonly_user": is_readonly,
            },
            request=request
        )
        return JsonResponse({"status": "success", "html": html, "count": paginator.count})

    # Build stages_meta



    all_stages = [



        {"id": i, "title": role_tuple[2], "role": role_tuple[1], "unit": role_tuple[0]}



        for i, role_tuple in HousingDossier.STAGE_ROLES.items()



    ]



    if is_full_admin:



        stages_meta = all_stages



    else:



        stages_meta = [stg for stg in all_stages if stg["id"] in user_allowed_stages]







    # Compute stuck breakdown and annotate stages_meta with counts (excluding archived rejected red dossiers)



    from django.db.models import Count



    active_dossiers_qs = HousingDossier.objects.exclude(status__in=["REJECTED_RED", "DELETED"])

    total_active_count = active_dossiers_qs.count()



    counts_by_stage = dict(active_dossiers_qs.values_list('current_stage').annotate(cnt=Count('id')))



    # Calculate signed counts for Stage 17 & Stage 18
    s17_signed_dossier_ids = set(
        WorkflowSignatureLog.objects.filter(
            from_stage__contains="17",
            action__in=["SIGN", "APPROVE", "SIGN_EXCEL"]
        ).values_list("dossier_id", flat=True)
    ) | set(
        DossierSignature.objects.filter(
            slot_key="decile_facility"
        ).exclude(signer_name="").values_list("dossier_id", flat=True)
    ) | set(
        HousingDossier.objects.filter(
            is_decile_loan_confirmed=True
        ).values_list("id", flat=True)
    )

    s18_signed_dossier_ids = set(
        WorkflowSignatureLog.objects.filter(
            from_stage__contains="18",
            action__in=["SIGN", "APPROVE", "SIGN_EXCEL"]
        ).values_list("dossier_id", flat=True)
    ) | set(
        DossierSignature.objects.filter(
            slot_key__in=["revenue", "applicant_settlement"]
        ).exclude(signer_name="").values_list("dossier_id", flat=True)
    ) | set(
        HousingDossier.objects.filter(
            is_preparation_checks_confirmed=True
        ).values_list("id", flat=True)
    )

    stage17_signed_count = len(s17_signed_dossier_ids)
    stage18_signed_count = len(s18_signed_dossier_ids)

    for stg in stages_meta:
        stg["count"] = counts_by_stage.get(stg["id"], 0)
        if stg["id"] == 17:
            stg["signed_count"] = stage17_signed_count
        elif stg["id"] == 18:
            stg["signed_count"] = stage18_signed_count
        else:
            stg["signed_count"] = None

    stage_breakdown = []



    for stg in all_stages:



        cnt = counts_by_stage.get(stg["id"], 0)



        if cnt > 0:



            stage_breakdown.append({



                "stage_id": stg["id"],



                "title": stg["title"],



                "role": stg["role"],



                "unit": stg["unit"],



                "count": cnt,



            })







    admin_stats = {}



    stages_analysis = []



    projects_breakdown = []



    recent_activity_logs = []



    red_all_cond = (

        models.Q(applicant_form_j_status__icontains="قرمز") |

        models.Q(spouse_form_j_status__icontains="قرمز") |

        models.Q(status__in=["REJECTED_RED", "REJECT_RED_PENDING"])

    )

    red_form_j_cnt = HousingDossier.objects.filter(red_all_cond).count()

    red_pending_cnt = HousingDossier.objects.filter(status="REJECT_RED_PENDING").count()

    deleted_cnt = HousingDossier.objects.filter(status="DELETED").count()

    deleted_total_cnt = HousingDossier.objects.filter(status__in=["DELETED", "REJECTED_RED"]).count()



    checks_ticked_cond = (

        (

            models.Q(is_cash_rent_confirmed=True) |

            models.Q(is_preparation_checks_confirmed=True) |

            models.Q(is_decile_loan_confirmed=True)

        ) &

        models.Q(is_locked=False) &

        ~models.Q(status__in=["REJECTED_RED", "DELETED"])

    )

    checks_ticked_cnt = HousingDossier.objects.filter(checks_ticked_cond).count() if can_view_approved_checks else 0



    stage17_18_qs = HousingDossier.objects.filter(

        is_locked=False,

    ).exclude(status__in=["REJECTED_RED", "DELETED"])

    loan_visit_date_cnt = stage17_18_qs.filter(
        models.Q(loan_visit_date__gt="") | models.Q(visit_date__gt="")
    ).count()

    prep_visit_date_cnt = stage17_18_qs.filter(
        prep_visit_date__gt=""
    ).count()

    visit_date_17_18_cnt = stage17_18_qs.filter(
        models.Q(loan_visit_date__gt="") | models.Q(prep_visit_date__gt="") | models.Q(visit_date__gt="")
    ).count()

    loan_shipped_cnt = stage17_18_qs.filter(is_loan_sent_to_directorate=True).count()

    loan_not_shipped_cnt = stage17_18_qs.filter(current_stage__gte=17, is_loan_sent_to_directorate=False).count()

    prep_shipped_cnt = stage17_18_qs.filter(is_prep_sent_to_directorate=True).count()

    prep_not_shipped_cnt = stage17_18_qs.filter(current_stage__gte=17, is_prep_sent_to_directorate=False).count()



    if is_full_admin:



        total_all_count = total_active_count



        p1_cnt = sum(counts_by_stage.get(i, 0) for i in range(1, 9))



        p2_cnt = sum(counts_by_stage.get(i, 0) for i in range(9, 11))



        p3_cnt = sum(counts_by_stage.get(i, 0) for i in range(11, 16))



        p4_cnt = sum(counts_by_stage.get(i, 0) for i in range(16, 23))



        completed_cnt = active_dossiers_qs.filter(is_locked=True).count()



        returned_cnt = active_dossiers_qs.filter(status="RETURNED").count()



        in_progress_cnt = total_all_count - completed_cnt







        admin_stats = {



            "total": total_all_count,



            "total_all": HousingDossier.objects.count(),



            "in_progress": in_progress_cnt,



            "completed": completed_cnt,



            "returned": returned_cnt,



            "red_form_j": red_form_j_cnt,



            "red_pending_cnt": red_pending_cnt,



            "deleted_cnt": deleted_cnt,



            "deleted_total_cnt": deleted_total_cnt,



            "checks_ticked_cnt": checks_ticked_cnt,



            "p1_count": p1_cnt,



            "p2_count": p2_cnt,



            "p3_count": p3_cnt,



            "p4_count": p4_cnt,



            "p1_pct": round((p1_cnt / total_all_count * 100), 1) if total_all_count else 0,



            "p2_pct": round((p2_cnt / total_all_count * 100), 1) if total_all_count else 0,



            "p3_pct": round((p3_cnt / total_all_count * 100), 1) if total_all_count else 0,



            "p4_pct": round((p4_cnt / total_all_count * 100), 1) if total_all_count else 0,



        }







        for stg in all_stages:



            sid = stg["id"]



            cnt = counts_by_stage.get(sid, 0)



            pct = round((cnt / total_all_count * 100), 1) if total_all_count else 0



            if 1 <= sid <= 8:



                phase_title = "فاز ۱ · کارگزاری"



                phase_badge = "emerald"



            elif 9 <= sid <= 10:



                phase_title = "فاز ۲ · اداره کل"



                phase_badge = "blue"



            elif 11 <= sid <= 15:



                phase_title = "فاز ۳ · فنی و حقوقی"



                phase_badge = "amber"



            else:



                phase_title = "فاز ۴ · تسویه و بایگانی"



                phase_badge = "purple"







            stages_analysis.append({



                "id": sid,



                "title": stg["title"],



                "role": stg["role"],



                "unit": stg["unit"],



                "count": cnt,



                "percentage": pct,



                "phase_title": phase_title,



                "phase_badge": phase_badge,



            })







        projects_breakdown = list(



            HousingDossier.objects.values('project', 'site')



            .annotate(cnt=Count('id'))



            .order_by('-cnt')[:12]



        )



        for prj in projects_breakdown:



            prj["pct"] = round((prj["cnt"] / total_all_count * 100), 1) if total_all_count else 0







        recent_activity_logs = list(



            WorkflowSignatureLog.objects.select_related('dossier')



            .order_by('-timestamp')[:8]



        )







    user_allowed_titles = [f"مرحله {i} ({HousingDossier.STAGE_ROLES[i][2]})" for i in user_allowed_stages if i in HousingDossier.STAGE_ROLES]







    if sort == 'stage_asc':



        dossiers = dossiers.order_by('current_stage', 'archive_number')



    elif sort == 'stage_desc':



        dossiers = dossiers.order_by('-current_stage', 'archive_number')



    elif sort == 'archive_asc':



        dossiers = dossiers.order_by('archive_number')



    elif sort == 'archive_desc':



        dossiers = dossiers.order_by('-archive_number')



    elif sort == 'name_asc':



        dossiers = dossiers.order_by('full_name')



    elif sort == 'date_desc':



        dossiers = dossiers.order_by('-updated_at')



    else:



        dossiers = dossiers.order_by('current_stage', 'archive_number')







    # Server-side pagination: 50 dossiers per page (expanded for comma-separated multi-ID search)



    dossiers = dossiers.prefetch_related('check_items')
    per_page = max(50, len(comma_items) + 10) if len(comma_items) > 1 else 50

    paginator = Paginator(dossiers, per_page)



    page_number = request.GET.get('page', 1)



    try:



        page_obj = paginator.page(page_number)



    except PageNotAnInteger:



        page_obj = paginator.page(1)



    except EmptyPage:



        page_obj = paginator.page(paginator.num_pages)







    setattr(page_obj, 'count', paginator.count)



    _attach_dossier_list_extras(page_obj.object_list)







    context = {



        "dossiers": page_obj,



        "page_obj": page_obj,



        "paginator": paginator,



        "dossiers_count": paginator.count,



        "current_sort": sort,



        "query": query,



        "stage_filter": stage_filter,



        "stages_meta": stages_meta,



        "is_full_admin": is_full_admin,

        "is_stage17_18_user": is_stage17_18_user,

        "active_tab_1718": tab_filter,

        "count_stage1718": count_stage1718,

        "count_other": count_other,

        "count_all": count_all,



        "user_profile": profile,



        "user_allowed_stages": user_allowed_stages,



        "user_allowed_titles": user_allowed_titles,



        "stage_breakdown": stage_breakdown,



        "admin_stats": admin_stats,



        "stages_analysis": stages_analysis,



        "projects_breakdown": projects_breakdown,



        "recent_activity_logs": recent_activity_logs,



        "elided_page_range": getattr(paginator, "get_elided_page_range")(number=page_obj.number, on_each_side=2, on_ends=1),



        "total_all_dossiers": total_active_count if is_full_admin else paginator.count,



        "status_filter": status_filter,



        "has_active_filters": has_active_filters,



        "red_form_j_cnt": red_form_j_cnt,



        "red_pending_cnt": red_pending_cnt,



        "deleted_cnt": deleted_cnt,



        "deleted_total_cnt": deleted_total_cnt,



        "checks_ticked_cnt": checks_ticked_cnt,



        "can_view_approved_checks": can_view_approved_checks,



        "is_check_admin": is_check_admin,



        "can_manage_directorate_shipments": can_manage_directorate_shipments,



        "visit_date_17_18_cnt": visit_date_17_18_cnt,
        "loan_visit_date_cnt": loan_visit_date_cnt,
        "prep_visit_date_cnt": prep_visit_date_cnt,
        "stage17_signed_count": stage17_signed_count,
        "stage18_signed_count": stage18_signed_count,



        "loan_shipped_cnt": loan_shipped_cnt,



        "loan_not_shipped_cnt": loan_not_shipped_cnt,



        "prep_shipped_cnt": prep_shipped_cnt,



        "prep_not_shipped_cnt": prep_not_shipped_cnt,



        "pending_red_dossiers": list(HousingDossier.objects.filter(status="REJECT_RED_PENDING").order_by("-updated_at")[:10]),



    }



    if request.GET.get('ajax') == '1':

        from django.template.loader import render_to_string

        html = render_to_string("dossiers/partials/table_rows.html", {"dossiers": page_obj, "can_manage_directorate_shipments": can_manage_directorate_shipments}, request=request)

        return JsonResponse({"status": "success", "html": html, "count": paginator.count})



    return render(request, "dossiers/list.html", context)





_SIGNED_HISTORY_ACTIONS = ("SIGN", "SIGN_EXCEL", "ARCHIVE", "SUBMIT")





def _format_sig_date_time(dt=None, ds_obj=None):

    """Return ``(jalali_date, time_hhmm)`` strings from a datetime or DossierSignature."""

    if ds_obj is not None:

        d_part = (ds_obj.date_part or "").strip()

        t_part = (ds_obj.time_part or "").strip()

        if d_part:

            if not t_part and dt is not None:

                t_part = to_jalali_str(dt, "%H:%M")

            return d_part, t_part

    if dt is not None:

        return to_jalali_str(dt, "%Y/%m/%d"), to_jalali_str(dt, "%H:%M")

    return "", ""





def _resolve_user_signature_map(dossier_ids, target_actors, include_fallback=False):

    """Map dossier_id -> viewer signature date/time dict, with optional admin fallback."""

    if not dossier_ids:

        return {}



    logs_qs = WorkflowSignatureLog.objects.filter(

        dossier_id__in=dossier_ids,

        action__in=_SIGNED_HISTORY_ACTIONS,

    )

    if not include_fallback:

        logs_qs = logs_qs.filter(actor__in=target_actors)

    logs_qs = logs_qs.order_by("timestamp", "id")



    target_logs = {}

    fallback_logs = {}

    for slog in logs_qs:

        if slog.actor in target_actors:

            target_logs[slog.dossier_id] = slog

        if include_fallback:

            fallback_logs[slog.dossier_id] = slog



    missing_target_ids = [did for did in dossier_ids if did not in target_logs]

    target_ds = {}

    fallback_ds = {}

    if missing_target_ids:

        ds_qs = DossierSignature.objects.filter(dossier_id__in=missing_target_ids)

        if not include_fallback:

            ds_qs = ds_qs.filter(

                models.Q(signer_name__in=target_actors) | models.Q(uploaded_by__in=target_actors)

            )

        else:

            ds_qs = ds_qs.exclude(signer_name="")

        for ds_obj in ds_qs.order_by("uploaded_at", "id"):

            if ds_obj.signer_name in target_actors or ds_obj.uploaded_by in target_actors:

                target_ds[ds_obj.dossier_id] = ds_obj

            if include_fallback and ds_obj.signer_name:

                fallback_ds[ds_obj.dossier_id] = ds_obj



    resolved = {}

    for did in dossier_ids:

        if did in target_logs:

            slog = target_logs[did]

            d_str, t_str = _format_sig_date_time(dt=slog.timestamp)

            resolved[did] = {

                "date": d_str,

                "time": t_str,

                "actor": slog.actor,

                "not_signed_by_viewer": False,

            }

        elif did in target_ds:

            ds_obj = target_ds[did]

            d_str, t_str = _format_sig_date_time(dt=ds_obj.uploaded_at, ds_obj=ds_obj)

            resolved[did] = {

                "date": d_str,

                "time": t_str,

                "actor": ds_obj.signer_name or ds_obj.uploaded_by,

                "not_signed_by_viewer": False,

            }

        elif include_fallback and did in fallback_logs:

            slog = fallback_logs[did]

            d_str, t_str = _format_sig_date_time(dt=slog.timestamp)

            resolved[did] = {

                "date": d_str,

                "time": t_str,

                "actor": slog.actor,

                "not_signed_by_viewer": True,

            }

        elif include_fallback and did in fallback_ds:

            ds_obj = fallback_ds[did]

            d_str, t_str = _format_sig_date_time(dt=ds_obj.uploaded_at, ds_obj=ds_obj)

            resolved[did] = {

                "date": d_str,

                "time": t_str,

                "actor": ds_obj.signer_name or ds_obj.uploaded_by,

                "not_signed_by_viewer": True,

            }

    return resolved





@login_required(login_url='login')

@ensure_csrf_cookie

def signed_dossiers_list_view(request):

    """

    Second Home Screen: History of signed documents/dossiers for users and admins.

    Shows dossiers where the user (or anyone in system for admin) has executed a signature.

    Strictly view-only mode.

    """

    from django.db.models import OuterRef, Subquery

    from django.db.models.functions import Coalesce



    profile = getattr(request.user, 'profile', None)

    is_super = request.user.is_superuser

    is_staff = request.user.is_staff

    is_chief = bool(profile and profile.is_housing_chief)

    is_system = bool(profile and profile.organization == 'system')

    is_all_stages = bool(profile and profile.allowed_stages == 'all')

    is_readonly = bool(profile and getattr(profile, 'is_readonly', False))

    is_full_admin = is_super or is_staff or is_chief or is_system or is_all_stages or is_readonly



    actor_names = {u.strip() for u in [getattr(profile, 'full_name', ''), request.user.get_full_name(), request.user.username] if u and u.strip()}



    signer_filter = request.GET.get('signer', '').strip()



    if is_full_admin:

        if signer_filter:

            signed_dossier_ids = set(

                WorkflowSignatureLog.objects.filter(

                    actor=signer_filter,

                    action__in=_SIGNED_HISTORY_ACTIONS,

                ).values_list('dossier_id', flat=True).distinct()

            )

        else:

            signed_dossier_ids = set(

                WorkflowSignatureLog.objects.filter(

                    action__in=_SIGNED_HISTORY_ACTIONS,

                ).values_list('dossier_id', flat=True).distinct()

            )

            dossier_sig_ids = set(

                DossierSignature.objects.exclude(signer_name="").values_list('dossier_id', flat=True).distinct()

            )

            signed_dossier_ids = signed_dossier_ids.union(dossier_sig_ids)



        all_signers = list(

            WorkflowSignatureLog.objects.filter(action__in=_SIGNED_HISTORY_ACTIONS)

            .values_list('actor', flat=True)

            .distinct()

        )

        all_signers = sorted([s for s in all_signers if s and s.strip()])

    else:

        signed_dossier_ids = set(

            WorkflowSignatureLog.objects.filter(

                actor__in=actor_names,

                action__in=_SIGNED_HISTORY_ACTIONS,

            ).values_list('dossier_id', flat=True).distinct()

        )

        dossier_sig_ids = set(

            DossierSignature.objects.filter(

                models.Q(signer_name__in=actor_names) | models.Q(uploaded_by__in=actor_names)

            ).values_list('dossier_id', flat=True).distinct()

        )

        signed_dossier_ids = signed_dossier_ids.union(dossier_sig_ids)

        all_signers = []



    target_actors = {signer_filter} if (is_full_admin and signer_filter) else actor_names

    include_fallback = bool(is_full_admin and not signer_filter)



    target_log_ts = WorkflowSignatureLog.objects.filter(

        dossier=OuterRef('pk'),

        actor__in=target_actors,

        action__in=_SIGNED_HISTORY_ACTIONS,

    ).order_by('-timestamp', '-id').values('timestamp')[:1]

    target_ds_ts = DossierSignature.objects.filter(

        dossier=OuterRef('pk'),

    ).filter(

        models.Q(signer_name__in=target_actors) | models.Q(uploaded_by__in=target_actors)

    ).order_by('-uploaded_at', '-id').values('uploaded_at')[:1]



    if include_fallback:

        any_log_ts = WorkflowSignatureLog.objects.filter(

            dossier=OuterRef('pk'),

            action__in=_SIGNED_HISTORY_ACTIONS,

        ).order_by('-timestamp', '-id').values('timestamp')[:1]

        any_ds_ts = DossierSignature.objects.filter(

            dossier=OuterRef('pk'),

        ).exclude(signer_name="").order_by('-uploaded_at', '-id').values('uploaded_at')[:1]

        signed_sort_expr = Coalesce(

            Subquery(target_log_ts),

            Subquery(target_ds_ts),

            Subquery(any_log_ts),

            Subquery(any_ds_ts),

            models.F('updated_at'),

        )

    else:

        signed_sort_expr = Coalesce(

            Subquery(target_log_ts),

            Subquery(target_ds_ts),

            models.F('updated_at'),

        )



    dossiers = HousingDossier.objects.filter(id__in=signed_dossier_ids).annotate(

        signed_sort_at=signed_sort_expr

    )



    query = request.GET.get('q', '').strip()

    sort = request.GET.get('sort', 'date_desc').strip()



    if query:

        whole_cond = get_token_search_condition(query)

        tokens = [t for t in query.split() if t.strip()]

        meaningful_tokens = [t for t in tokens if t != "مرحله"]



        if len(meaningful_tokens) > 1:

            token_cond = models.Q()

            for t in meaningful_tokens:

                token_cond &= get_token_search_condition(t)

            combined = token_cond

        else:

            combined = whole_cond



        dossiers = dossiers.filter(combined).distinct()



    if sort == 'stage_asc':

        dossiers = dossiers.order_by('current_stage', 'archive_number')

    elif sort == 'stage_desc':

        dossiers = dossiers.order_by('-current_stage', 'archive_number')

    elif sort == 'archive_asc':

        dossiers = dossiers.order_by('archive_number')

    elif sort == 'archive_desc':

        dossiers = dossiers.order_by('-archive_number')

    elif sort == 'name_asc':

        dossiers = dossiers.order_by('full_name')

    elif sort in ('date_asc', 'signed_asc'):

        dossiers = dossiers.order_by('signed_sort_at', 'archive_number')

    else:

        dossiers = dossiers.order_by('-signed_sort_at', '-archive_number')



    total_count = dossiers.count()

    completed_count = dossiers.filter(models.Q(current_stage=22) | models.Q(is_locked=True)).count()

    in_progress_count = total_count - completed_count



    paginator = Paginator(dossiers, 50)

    page_number = request.GET.get('page', 1)

    try:

        page_obj = paginator.page(page_number)

    except PageNotAnInteger:

        page_obj = paginator.page(1)

    except EmptyPage:

        page_obj = paginator.page(paginator.num_pages)



    setattr(page_obj, 'count', paginator.count)



    page_dossier_ids = [d.id for d in page_obj]

    user_sig_map = _resolve_user_signature_map(

        page_dossier_ids,

        target_actors=target_actors,

        include_fallback=include_fallback,

    )

    for d in page_obj:

        d.user_sig_info = user_sig_map.get(d.id, None)



    context = {

        "dossiers": page_obj,

        "page_obj": page_obj,

        "paginator": paginator,

        "dossiers_count": paginator.count,

        "current_sort": sort,

        "query": query,

        "signer_filter": signer_filter,

        "all_signers": all_signers,

        "is_full_admin": is_full_admin,

        "user_profile": profile,

        "total_signed_count": total_count,

        "completed_count": completed_count,

        "in_progress_count": in_progress_count,

        "elided_page_range": getattr(paginator, "get_elided_page_range")(number=page_obj.number, on_each_side=2, on_ends=1),

        "is_signed_history": True,

    }



    if request.GET.get('ajax') == '1':

        from django.template.loader import render_to_string

        html = render_to_string("dossiers/partials/signed_table_rows.html", {

            "dossiers": page_obj,

            "is_full_admin": is_full_admin,

            "signer_filter": signer_filter,

        }, request=request)

        return JsonResponse({"status": "success", "html": html, "count": paginator.count})



    return render(request, "dossiers/signed_list.html", context)





def _get_dossier_by_pk(pk):

    from django.http import Http404

    try:
        num = int(pk)
    except (ValueError, TypeError):
        raise Http404(f"شناسه پرونده نامعتبر است: {pk}")

    if num >= 100001:
        d = HousingDossier.objects.filter(archive_number=num).first()
        if not d:
            d = HousingDossier.objects.filter(id=num).first()
    else:
        d = HousingDossier.objects.filter(id=num).first()
        if not d:
            d = HousingDossier.objects.filter(archive_number=num).first()

    if not d:
        raise Http404(f"پرونده با شناسه {pk} یافت نشد.")

    return d





@login_required(login_url='login')



def dossier_detail_view(request, pk):



    """



    Main interactive workspace view for a single housing dossier across its 21-stage workflow.



    Restricts access so experts can ONLY open dossiers currently stuck at their permitted stage.



    Admins, superusers, and Housing Chief have full access to inspect all dossiers.



    """



    dossier = _get_dossier_by_pk(pk)







    profile = getattr(request.user, 'profile', None)



    is_super = request.user.is_superuser



    is_staff = request.user.is_staff



    is_chief = bool(profile and profile.is_housing_chief)



    is_system = bool(profile and profile.organization == 'system')



    is_all_stages = bool(profile and profile.allowed_stages == 'all')

    is_readonly = bool(profile and getattr(profile, 'is_readonly', False))



    is_full_admin = (is_super or is_staff or is_chief or is_system or is_all_stages) and not is_readonly



    view_only = request.GET.get('view_only') == '1' or request.GET.get('read_only') == '1' or is_readonly

    actor_names = {u.strip() for u in [getattr(profile, 'full_name', ''), request.user.get_full_name(), request.user.username] if u and u.strip()}

    has_signed_dossier = False

    if not is_full_admin and not is_readonly:

        has_signed_dossier = WorkflowSignatureLog.objects.filter(

            dossier=dossier,

            actor__in=actor_names,

            action__in=["SIGN", "SIGN_EXCEL", "ARCHIVE", "SUBMIT"]

        ).exists() or DossierSignature.objects.filter(

            dossier=dossier,

            signer_name__in=actor_names

        ).exists()



    can_manage_shipments = can_user_manage_stage17_18_tracking(request.user)

    if not is_full_admin and not is_readonly:

        user_allowed = [int(s.strip()) for s in profile.allowed_stages.split(',') if s.strip().isdigit()] if profile and profile.allowed_stages else []

        is_user_stage17_18 = bool(set(user_allowed) & {17, 18}) or can_manage_shipments

        can_open_s1718 = is_user_stage17_18 and (not dossier.is_locked) and (dossier.status not in ("REJECTED_RED", "DELETED"))

        if dossier.is_locked or (dossier.current_stage not in user_allowed and not can_open_s1718):

            if has_signed_dossier:

                view_only = True

            else:

                messages.warning(

                    request,

                    f"عدم دسترسی: پرونده شماره #{dossier.archive_number} هم‌اکنون در مرحله {dossier.current_stage} ({dossier.current_stage_title}) متوقف است. شما صرفاً مجاز به کار بر روی پرونده‌های متوقف در مراحل تخصصی خود ({profile.allowed_stages if profile else 'هیچکدام'}) می‌باشید."

                )

                return redirect("dossier_list")



    attachments = dossier.attachments.all().order_by("stage", "-uploaded_at")



    audit_logs = dossier.audit_logs.all().order_by("-timestamp")







    attachments_data = [

        _serialize_dossier_attachment(att, user=request.user, dossier=dossier)

        for att in attachments

    ]







    audit_logs_data = [



        {



            "step": int(log.from_stage.split(":")[0].replace("مرحله", "").strip()) if "مرحله" in log.from_stage and log.from_stage.split(":")[0].replace("مرحله", "").strip().isdigit() else dossier.current_stage,



            "fromStage": log.from_stage,



            "toStage": log.to_stage,



            "actor": log.actor,



            "role": log.role,



            "action": log.action,



            "actionLabel": log.action_label,



            "timestamp": to_jalali_str(log.timestamp, "%Y/%m/%d %H:%M:%S"),



            "hash": log.signature_hash,



            "notes": log.notes



        }



        for log in audit_logs



    ]







    # 1. Check entries for BankCheckTracker (تسهیلات وام دهک)



    check_items_list = []



    for item in dossier.check_items.filter(check_type="LOAN").order_by("row_number", "id"):



        check_items_list.append({



            "id": item.id,



            "row_number": item.row_number,



            "cash_date": item.cash_date,



            "check_amount": item.check_amount,



            "check_sayadi_code": item.check_sayadi_code,



            "bank_name": item.bank_name,



        })



    if not check_items_list and dossier.check_entries_json and dossier.check_entries_json.strip() not in ("[]", ""):



        try:



            check_items_list = json.loads(dossier.check_entries_json)



        except Exception:



            pass



    if not check_items_list:



        check_items_list = [



            {"row_number": 1, "cash_date": "", "check_amount": 0, "check_sayadi_code": "", "bank_name": ""}



        ]







    # 2. Preparation Check entries for tashilatCheck (اقساط آماده‌سازی)



    prep_check_items_list = []



    for item in dossier.check_items.filter(check_type="PREPARATION").order_by("row_number", "id"):



        prep_check_items_list.append({



            "id": item.id,



            "row_number": item.row_number,



            "cash_date": item.cash_date,



            "check_amount": item.check_amount,



            "check_sayadi_code": item.check_sayadi_code,



            "bank_name": item.bank_name,



        })



    if not prep_check_items_list and dossier.preparation_check_entries_json and dossier.preparation_check_entries_json.strip() not in ("[]", ""):



        try:



            prep_check_items_list = json.loads(dossier.preparation_check_entries_json)



        except Exception:



            pass



    if not prep_check_items_list:



        prep_check_items_list = [



            {"row_number": 1, "cash_date": "", "check_amount": 0, "check_sayadi_code": "", "bank_name": ""}



        ]



    # Auto-calculate and pre-fill Section 9 land values in memory if empty or zero

    if not dossier.is_locked and (dossier.renovation_code or dossier.plot_number or dossier.main_plaque or dossier.project):

        if not dossier.total_land_share or dossier.current_year_rent == 0:

            from .land_rates import apply_land_calculation

            apply_land_calculation(dossier)



    dossier_data = {

        "id": dossier.id,

        "url_pk": dossier.url_pk,

        "archive_number": dossier.archive_number,



        "current_stage": dossier.current_stage,



        "is_locked": dossier.is_locked,



        "status": dossier.status,



        "is_red_form_j": dossier.is_red_form_j,



        "is_rejected": dossier.is_rejected,



        "is_deleted": dossier.is_deleted,



        "deletion_reason": dossier.deletion_reason or "",



        "deleted_by": dossier.deleted_by or "",



        "deleted_at": to_jalali_str(dossier.deleted_at, "%Y/%m/%d %H:%M") if dossier.deleted_at else "",



        "rejection_letter_number": dossier.rejection_letter_number or "",



        "rejection_letter_date": dossier.rejection_letter_date or "",



        "rejection_reason": dossier.rejection_reason or "",



        "rejected_by": dossier.rejected_by or "",



        "return_reason": dossier.return_reason,



        "return_by": dossier.return_by,



        "return_from_stage": dossier.return_from_stage,



        "form": {



            "first_name": dossier.first_name,



            "last_name": dossier.last_name,



            "full_name": dossier.full_name,



            "father_name": dossier.father_name,



            "national_id": dossier.national_id,



            "birth_date": dossier.birth_date,



            "applicant_id_number": dossier.applicant_id_number or "",



            "applicant_birth_place": dossier.applicant_birth_place or "",



            "applicant_phone": dossier.applicant_phone or "",



            "applicant_address": dossier.applicant_address or "",



            "applicant_postal_code": dossier.applicant_postal_code or "",



            "applicant_landline_phone": dossier.applicant_landline_phone or "",



            "applicant_id_serial": dossier.applicant_id_serial or "",



            "selection_rank": dossier.selection_rank,



            "form_j_questionnaire_number": (dossier.form_j_number or dossier.form_j_questionnaire_number or "").strip(),



            "computer_code": getattr(dossier, "computer_code", "") or "",



            "applicant_form_j_status": dossier.applicant_form_j_status or "سبز (استعلام شده)",



            "applicant_form_j_directorate_status": dossier.applicant_form_j_directorate_status or "تایید نهایی اداره کل",



            "applicant_form_j_red_description": dossier.applicant_form_j_red_description or "",



            "form_j_registration_type": getattr(dossier, "form_j_registration_type", "خودکار") or "خودکار",



            "spouse_first_name": dossier.spouse_first_name,



            "spouse_last_name": dossier.spouse_last_name,



            "spouse_full_name": dossier.spouse_full_name,



            "spouse_father_name": dossier.spouse_father_name,



            "spouse_national_id": dossier.spouse_national_id,



            "spouse_birth_date": dossier.spouse_birth_date,



            "spouse_id_number": dossier.spouse_id_number,



            "spouse_id_serial": dossier.spouse_id_serial or "",



            "spouse_birth_place": dossier.spouse_birth_place,



            "spouse_form_j_status": dossier.spouse_form_j_status or "سبز (استعلام شده)",



            "spouse_form_j_directorate_status": dossier.spouse_form_j_directorate_status or "تایید نهایی اداره کل",



            "spouse_form_j_red_description": dossier.spouse_form_j_red_description or "",



            "marital_status": dossier.marital_status,



            "is_married_confirmed": dossier.is_married_confirmed,



            "decile": dossier.decile,



            "site": dossier.site,



            "project": dossier.project,



            "project_code": dossier.project_code or "",



            "bank_name": dossier.bank_name or "",



            "bank_branch": dossier.bank_branch or "",



            "renovation_code": dossier.renovation_code or "",



            "construction_type": dossier.construction_type,



            "block_name": dossier.block_name,



            "block_code": dossier.block_code or "",



            "floor_number": dossier.floor_number,



            "unit_number": dossier.unit_number,



            "unit_code": dossier.unit_code or "",



            "bedroom_count": dossier.bedroom_count or 2,



            "unit_direction": dossier.unit_direction or ("شمالی" if is_villa_construction(dossier.site, dossier.construction_type) else "شمال غربی"),



            "net_unit_area": float(dossier.net_unit_area) if dossier.net_unit_area else 0.0,



            "common_area": float(dossier.common_area) if dossier.common_area else 0.0,



            "total_area": float(dossier.total_area) if dossier.total_area else 0.0,



            "unit_area": float(dossier.unit_area) if dossier.unit_area else 0.0,



            "storage_number": dossier.storage_number,



            "storage_area": float(dossier.storage_area) if dossier.storage_area else 0.0,



            "parking_number": dossier.parking_number,



            "parking_area": float(dossier.parking_area) if dossier.parking_area else 0.0,





            "registration_section": dossier.registration_section,



            "main_plaque": dossier.main_plaque,



            "separated_plaque": dossier.separated_plaque,



            "sub_plaque": dossier.sub_plaque,



            "plot_number": dossier.plot_number,



            "base_cost_without_loan": dossier.base_cost_without_loan,



            "bank_loan_amount": dossier.bank_loan_amount or 6500000000,



            "fund_loan_amount": dossier.fund_loan_amount,



            "contractor_letter_amount": dossier.contractor_letter_amount,



            "decile_loan_amount": dossier.decile_loan_amount,



            "applicant_equity": dossier.applicant_equity,



            "is_sms_sent": dossier.is_sms_sent,



            "sms_sent_date": getattr(dossier, "sms_sent_date", "") or "",



            "is_equity_funded": dossier.is_equity_funded,



            "bank_letter_number": dossier.bank_letter_number if dossier.is_sent_to_bank else "",

            "bank_letter_date": dossier.bank_letter_date if dossier.is_sent_to_bank else "",

            "is_added_to_bank_shipment_list": dossier.is_added_to_bank_shipment_list,

            "is_sent_to_bank": dossier.is_sent_to_bank,

            "bank_sent_date": dossier.bank_sent_date if dossier.is_sent_to_bank else "",

            "bank_sent_letter_number": dossier.bank_sent_letter_number if dossier.is_sent_to_bank else "",



            "form_j_number": (dossier.form_j_number or dossier.form_j_questionnaire_number or "").strip(),



            "has_installment_booklet": dossier.has_installment_booklet,



            "is_installment_booklet_confirmed": dossier.is_installment_booklet_confirmed,



            "is_land_deed_confirmed": dossier.is_land_deed_confirmed,



            "deed_number": getattr(dossier, "deed_number", "") or "",



            "deed_date": getattr(dossier, "deed_date", "") or "",



            "has_info_form": dossier.has_info_form,



            "has_form_j": dossier.has_form_j,



            "has_affidavit": dossier.has_affidavit,



            "has_sana": dossier.has_sana,



            "has_national_id_doc": dossier.has_national_id_doc,



            "total_land_share": float(dossier.total_land_share) if dossier.total_land_share else None,



            "past_years_rent": dossier.past_years_rent,



            "current_year_rent": dossier.current_year_rent,



            "land_lease_year": dossier.land_lease_year,



            "preparation_cost": dossier.preparation_cost,



            "cash_preparation_amount": dossier.cash_preparation_amount,



            "non_cash_preparation_amount": dossier.non_cash_preparation_amount,



            "is_cash_rent_confirmed": dossier.is_cash_rent_confirmed,

            "cash_rent_confirmed_by": dossier.cash_rent_confirmed_by,

            "cash_rent_confirmed_at": dossier.cash_rent_confirmed_at_jalali,



            "is_decile_loan_confirmed": dossier.is_decile_loan_confirmed,

            "loan_checks_confirmed_by": dossier.loan_checks_confirmed_by,

            "loan_checks_confirmed_at": dossier.loan_checks_confirmed_at_jalali,



            "decile_loan_bank": dossier.decile_loan_bank or "",



            "decile_bank_letter_number": dossier.decile_bank_letter_number or "",



            "decile_bank_letter_date": dossier.decile_bank_letter_date or "",



            "supported_institution": dossier.supported_institution or "هیچکدام",



            "check_count": dossier.check_count or len(check_items_list),



            "check_amount": dossier.check_amount,



            "last_check_amount": dossier.last_check_amount,



            "total_check_amount": dossier.total_check_amount or sum(c.get("check_amount", 0) for c in check_items_list),







            "commitment_number": dossier.commitment_number or "",



            "commitment_date": dossier.commitment_date or "",
            "loan_has_promissory_note": bool(dossier.loan_has_promissory_note),
            "loan_promissory_number": dossier.loan_promissory_number or "",
            "loan_promissory_amount": dossier.loan_promissory_amount or 0,
            "loan_promissory_date": dossier.loan_promissory_date or "",
            "loan_has_commitment_letter": bool(dossier.loan_has_commitment_letter),
            "loan_promissory_installments": dossier.get_loan_promissory_installments(),



            "check_entries": check_items_list,



            "tenant_price": dossier.tenant_price or 0,



            "tenant_code": dossier.tenant_code or "",



            "prepayment_code": dossier.prepayment_code or "",



            "preparation_service_fee": dossier.preparation_service_fee or 2000000,



            "preparation_check_entries": prep_check_items_list,



            "preparation_check_count": dossier.preparation_check_count or len(prep_check_items_list),



            "total_preparation_check_amount": dossier.total_preparation_check_amount or sum(c.get("check_amount", 0) for c in prep_check_items_list),
            "prep_has_promissory_note": bool(dossier.prep_has_promissory_note),
            "prep_promissory_number": dossier.prep_promissory_number or "",
            "prep_promissory_amount": dossier.prep_promissory_amount or 0,
            "prep_promissory_date": dossier.prep_promissory_date or "",
            "prep_commitment_number": dossier.prep_commitment_number or "",
            "prep_commitment_date": dossier.prep_commitment_date or "",
            "prep_has_commitment_letter": bool(dossier.prep_has_commitment_letter),
            "prep_promissory_installments": dossier.get_prep_promissory_installments(),



            "is_preparation_checks_confirmed": dossier.is_preparation_checks_confirmed,

            "prep_checks_confirmed_by": dossier.prep_checks_confirmed_by,

            "prep_checks_confirmed_at": dossier.prep_checks_confirmed_at_jalali,



            "rah_letter": dossier.rah_letter or "",



            "rah_letter_date": dossier.rah_letter_date or "",



            "notary_office_number": getattr(dossier, "notary_office_number", "") or "",



            "notary_letter_number": getattr(dossier, "notary_letter_number", "") or "",



            "notary_letter_date": getattr(dossier, "notary_letter_date", "") or "",



            "lease_contract_number": getattr(dossier, "lease_contract_number", "") or "",



            "lease_contract_date": getattr(dossier, "lease_contract_date", "") or "",



            "visit_date": getattr(dossier, "visit_date", "") or "",



            "visited_by": getattr(dossier, "visited_by", "") or "",



            "visited_at": dossier.visited_at_jalali,



            "is_loan_visited": bool(getattr(dossier, "is_loan_visited", False)),



            "loan_visit_date": getattr(dossier, "loan_visit_date", "") or "",



            "loan_visited_by": getattr(dossier, "loan_visited_by", "") or "",



            "loan_visited_at": dossier.loan_visited_at_jalali,

            "loan_processed_at": dossier.loan_processed_at_jalali,



            "is_prep_visited": bool(getattr(dossier, "is_prep_visited", False)),



            "prep_visit_date": getattr(dossier, "prep_visit_date", "") or "",



            "prep_visited_by": getattr(dossier, "prep_visited_by", "") or "",



            "prep_visited_at": dossier.prep_visited_at_jalali,

            "prep_processed_at": dossier.prep_processed_at_jalali,



            "is_loan_sent_to_directorate": bool(getattr(dossier, "is_loan_sent_to_directorate", False)),



            "loan_directorate_sent_date": getattr(dossier, "loan_directorate_sent_date", "") or "",



            "loan_directorate_sent_by": getattr(dossier, "loan_directorate_sent_by", "") or "",



            "loan_directorate_sent_at": dossier.loan_directorate_sent_at_jalali,



            "loan_directorate_shipment_code": dossier.loan_directorate_shipment.shipment_code if getattr(dossier, "loan_directorate_shipment", None) else "",



            "is_prep_sent_to_directorate": bool(getattr(dossier, "is_prep_sent_to_directorate", False)),



            "prep_directorate_sent_date": getattr(dossier, "prep_directorate_sent_date", "") or "",



            "prep_directorate_sent_by": getattr(dossier, "prep_directorate_sent_by", "") or "",



            "prep_directorate_sent_at": dossier.prep_directorate_sent_at_jalali,



            "prep_directorate_shipment_code": dossier.prep_directorate_shipment.shipment_code if getattr(dossier, "prep_directorate_shipment", None) else "",



        },



        "attachments": attachments_data,



        "audit_logs": audit_logs_data,



        "field_changes": [



            {



                "id": c.id,



                "fieldName": c.field_name,



                "fieldLabel": c.field_label,



                "oldValue": c.old_value if c.old_value is not None else "-",



                "newValue": c.new_value if c.new_value is not None else "-",



                "changedBy": c.changed_by,



                "role": c.role,



                "stage": c.stage,



                "timestamp": to_jalali_str(c.timestamp, "%Y/%m/%d %H:%M:%S"),



                "ipAddress": c.ip_address or "-"



            }



            for c in dossier.field_changes.exclude(field_name="check_service_fee").order_by("-timestamp")[:500]



        ],



    }







    profile = getattr(request.user, 'profile', None)



    is_chief = bool(profile and profile.is_housing_chief)



    is_check_admin = request.user.is_superuser or is_chief or bool(profile and getattr(profile, 'is_check_admin', False))



    if view_only or is_readonly:

        user_can_action = False

    else:

        user_can_action = (

            request.user.is_superuser

            or is_chief

            or (profile and profile.can_action_stage(dossier.current_stage))

            or (can_manage_shipments and not dossier.is_locked and dossier.status not in ("REJECTED_RED", "DELETED"))

        )



    can_view_audit = is_full_admin or request.user.is_superuser or is_chief or (profile and profile.can_view_all_audit_logs())







    # Calculate Signatures for every stage: Signer Name + Date & Time



    import re



    import jdatetime



    stage_signatures = {}



    for log in dossier.audit_logs.filter(action__in=["SIGN", "SIGN_EXCEL", "APPROVE", "ARCHIVE"]).order_by("timestamp"):



        m = re.search(r'مرحله\s+(\d+)', log.from_stage)



        if m:



            stg_idx = int(m.group(1))



            try:

                local_ts = timezone.localtime(log.timestamp) if timezone.is_aware(log.timestamp) else log.timestamp

                jdt = jdatetime.datetime.fromgregorian(datetime=local_ts)

                date_str = jdt.strftime("%Y/%m/%d - %H:%M")

            except Exception:

                date_str = log.timestamp.strftime("%Y/%m/%d %H:%M")



            stage_signatures[stg_idx] = {

                "actor": log.actor,

                "role": log.role or HousingDossier.STAGE_ROLES.get(stg_idx, ("-", "کارشناس اقدام", "-"))[1],

                "date": date_str,

                "action": log.action,

                "action_label": log.action_label,

            }



    # For any stage < current_stage without an explicit signature record:

    for stg_num in range(1, dossier.current_stage):

        if stg_num not in stage_signatures:

            default_role = HousingDossier.STAGE_ROLES.get(stg_num, ("-", "کارشناس اقدام‌کننده", "-"))[1]

            try:

                local_ca = timezone.localtime(dossier.created_at) if timezone.is_aware(dossier.created_at) else dossier.created_at

                jdt = jdatetime.datetime.fromgregorian(datetime=local_ca)

                default_date = jdt.strftime("%Y/%m/%d")

            except Exception:

                default_date = dossier.created_at.strftime("%Y/%m/%d")



            actor_name = default_role.split('(')[-1].replace(')', '').strip() if '(' in default_role else "کارشناس اقدام"



            stage_signatures[stg_num] = {



                "actor": actor_name,



                "role": default_role,



                "date": default_date,



                "action": "SIGN",



                "action_label": "تایید و امضای اولیه",



            }







    dossier_data["stage_signatures"] = stage_signatures



    dossier_data["user_can_action"] = user_can_action

    dossier_data["is_view_only"] = view_only



    dossier_data["is_chief"] = is_chief



    dossier_data["is_check_admin"] = is_check_admin



    dossier_data["current_role"] = dossier.current_role



    dossier_data["current_stage_title"] = dossier.current_stage_title







    # 14 Archival Signatures & Stage Permission Setup



    user_allowed_stages = get_user_allowed_stages_set(request.user)



    dossier_data["user_allowed_stages"] = "all" if user_allowed_stages == "all" else list(user_allowed_stages)



    dossier_data["is_superuser"] = request.user.is_superuser

    dossier_data["is_staff"] = request.user.is_staff



    dossier_data["stage_details"] = HousingDossier.STAGE_DETAILS

    dossier_data["projects_catalog"] = get_projects_catalog_payload()

    from .land_rates import (

        get_rate as _get_land_rate,

        get_villa_rate as _get_villa_rate,

        serialize_rate_breakdown as _serialize_land_rate,

        serialize_villa_rate_breakdown as _serialize_villa_rate,

    )

    if is_villa_construction(dossier.site, dossier.construction_type):

        _matched_villa = _get_villa_rate(

            project=dossier.project,

            main_plaque=dossier.main_plaque,

            separated_plaque=dossier.separated_plaque,

            sub_plaque=dossier.sub_plaque,

        )

        dossier_data["land_rate_info"] = _serialize_villa_rate(_matched_villa)

    else:

        _matched_rate = _get_land_rate(

            code=dossier.renovation_code,

            project=dossier.project,

            plot=dossier.plot_number,

            block=dossier.block_name or dossier.block_code,

        )

        dossier_data["land_rate_info"] = _serialize_land_rate(_matched_rate)

    dossier_data["is_full_admin"] = is_full_admin

    dossier_data["can_view_audit"] = can_view_audit

    dossier_data["can_manage_directorate_shipments"] = can_manage_shipments



    context = {



        "dossier": dossier,



        "is_full_admin": is_full_admin,



        "is_superuser": request.user.is_superuser,



        "is_staff": request.user.is_staff,



        "form_j_attachment": dossier.form_j_attachment,



        "stage_details": HousingDossier.STAGE_DETAILS,



        "attachments": attachments,



        "audit_logs": audit_logs,



        "field_changes": dossier.field_changes.exclude(field_name="check_service_fee").order_by("-timestamp")[:500],



        "archive_number": dossier.archive_number,



        "dossier_json": json.dumps(dossier_data, ensure_ascii=False),



        "user_can_action": user_can_action,

        "is_view_only": view_only,

        "is_readonly": view_only,



        "is_chief": is_chief,



        "is_check_admin": is_check_admin,



        "can_view_audit": can_view_audit,



        "can_manage_directorate_shipments": can_manage_shipments,



    }



    return render(request, "dossiers/detail.html", context)











@csrf_exempt



@transaction.atomic



def save_dossier_draft_view(request, pk):



    """



    Persists changes to the dossier's fields into the SQLite database with automated audit logging.



    Tracks who changed each field, when, and the exact before/after values.



    Enforces role-based permissions unless user is Superadmin or Housing Chief.



    """



    if request.method != "POST":



        return HttpResponseBadRequest("Only POST method allowed")







    dossier = _get_dossier_by_pk(pk)



    if dossier.is_locked:



        return JsonResponse({"status": "error", "message": "این پرونده نهایی و مختومه گردیده است و امکان ویرایش آن وجود ندارد."}, status=400)







    profile = getattr(request.user, 'profile', None)



    user_can_action = (

        request.user.is_superuser

        or (profile and profile.is_housing_chief)

        or (profile and profile.can_action_stage(dossier.current_stage))

        or (can_user_manage_stage17_18_tracking(request.user) and not dossier.is_locked and dossier.status not in ("REJECTED_RED", "DELETED"))

    )



    if not user_can_action:



        return JsonResponse({



            "status": "error",



            "message": f"شما دسترسی مجاز برای ویرایش اطلاعات در مرحله {dossier.current_stage} را ندارید. این مرحله در اختیار «{dossier.current_role}» یا رئیس مسکن می‌باشد."



        }, status=403)







    try:



        data = json.loads(request.body.decode('utf-8'))



    except Exception:



        data = request.POST







    # Update current_stage if explicitly passed



    if "current_stage" in data:



        try:



            stg = int(data.get("current_stage"))



            if 1 <= stg <= 22:



                dossier.current_stage = stg



        except (ValueError, TypeError):



            pass







    # Extract user identity and client IP



    if request.user.is_authenticated:



        profile = getattr(request.user, 'profile', None)



        actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



        actor_role = profile.role_title if profile and profile.role_title else str(data.get("role") or dossier.current_role).strip()



    else:



        actor_name = str(data.get("actor") or "کارشناس اقدام‌کننده").strip()



        actor_role = str(data.get("role") or dossier.current_role).strip()







    x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')



    if x_forwarded:



        ip_address = x_forwarded.split(',')[0].strip()



    else:



        ip_address = request.META.get('REMOTE_ADDR')







    parsed_updates = {}







    # String fields



    for field in [



        "full_name", "father_name", "birth_date", "applicant_phone",



        "form_j_questionnaire_number", "computer_code",



        "applicant_form_j_status", "applicant_form_j_directorate_status", "applicant_form_j_red_description",



        "spouse_full_name", "spouse_father_name", "spouse_national_id",



        "spouse_birth_date", "spouse_id_number", "spouse_birth_place",



        "spouse_form_j_status", "spouse_form_j_directorate_status", "spouse_form_j_red_description",



        "marital_status",



        "site", "project", "construction_type", "block_name", "block_code",



        "unit_code", "unit_direction", "registration_section",



        "bank_letter_number", "bank_letter_date", "land_lease_year",



        "decile_loan_bank", "decile_bank_letter_number", "decile_bank_letter_date", "supported_institution", "commitment_number", "commitment_date", "loan_promissory_number", "loan_promissory_date", "prep_promissory_number", "prep_promissory_date", "prep_commitment_number", "prep_commitment_date",



        "tenant_code", "prepayment_code", "rah_letter", "rah_letter_date",



        "bank_sent_date", "bank_sent_letter_number", "form_j_number",



        "applicant_id_number", "applicant_birth_place", "applicant_id_serial", "applicant_address", "applicant_postal_code", "applicant_landline_phone", "spouse_id_serial", "renovation_code",



        "first_name", "last_name", "spouse_first_name", "spouse_last_name",



        "bank_branch", "project_code", "bank_name", "form_j_registration_type", "sms_sent_date",



        "deed_number", "deed_date", "notary_office_number", "notary_letter_number", "notary_letter_date",



        "lease_contract_number", "lease_contract_date",



        "visit_date", "loan_visit_date", "prep_visit_date"



    ]:



        if field in data and data[field] is not None:



            parsed_updates[field] = str(data[field]).strip()







    if "first_name" in parsed_updates or "last_name" in parsed_updates:



        fn = parsed_updates.get("first_name", dossier.first_name or "")



        ln = parsed_updates.get("last_name", dossier.last_name or "")



        parsed_updates["full_name"] = f"{fn} {ln}".strip()



    if "spouse_first_name" in parsed_updates or "spouse_last_name" in parsed_updates:



        sfn = parsed_updates.get("spouse_first_name", dossier.spouse_first_name or "")



        sln = parsed_updates.get("spouse_last_name", dossier.spouse_last_name or "")



        parsed_updates["spouse_full_name"] = f"{sfn} {sln}".strip()







    # Integer fields



    for field in [



        "selection_rank", "decile", "floor_number", "unit_number", "bedroom_count",



        "storage_number", "parking_number",



        "main_plaque", "separated_plaque", "sub_plaque", "plot_number",



        "base_cost_without_loan", "bank_loan_amount", "fund_loan_amount", "contractor_letter_amount",



        "decile_loan_amount", "past_years_rent", "current_year_rent",



        "preparation_cost", "cash_preparation_amount", "non_cash_preparation_amount",



        "check_count", "check_amount", "last_check_amount", "total_check_amount",



        "tenant_price", "preparation_service_fee", "loan_promissory_amount", "prep_promissory_amount",



        "preparation_check_count", "total_preparation_check_amount"



    ]:



        if field in data:



            val = data[field]



            if val is None or val == "":



                if field in ["selection_rank", "storage_number", "parking_number", "main_plaque", "separated_plaque", "sub_plaque", "plot_number"]:



                    parsed_updates[field] = None



                elif field == "bank_loan_amount":



                    parsed_updates[field] = 6500000000



                else:



                    parsed_updates[field] = 0



            else:



                try:



                    parsed_updates[field] = int(val)



                except (ValueError, TypeError):



                    pass







    # Decimal / Float fields



    for field in [



        "unit_area", "storage_area", "parking_area", "total_land_share",



        "net_unit_area", "common_area", "total_area",

    ]:



        if field in data:



            val = data[field]



            if val is None or val == "":



                if field == "total_land_share":



                    parsed_updates[field] = None



                else:



                    parsed_updates[field] = 0.0



            else:



                try:



                    parsed_updates[field] = round(float(val), 2)



                except (ValueError, TypeError):



                    pass







    # Boolean fields



    for field in ["is_sms_sent", "is_equity_funded", "is_cash_rent_confirmed", "is_decile_loan_confirmed", "loan_has_promissory_note", "loan_has_commitment_letter", "prep_has_promissory_note", "prep_has_commitment_letter", "is_married_confirmed", "is_preparation_checks_confirmed", "is_added_to_bank_shipment_list", "is_sent_to_bank", "has_installment_booklet", "has_info_form", "has_form_j", "has_affidavit", "has_sana", "has_national_id_doc", "is_land_deed_confirmed"]:



        if field in data:



            val = data[field]



            parsed_updates[field] = bool(val) if not isinstance(val, str) else val.lower() in ("true", "1")



    # If SMS sent date is provided, ensure is_sms_sent is marked as True

    if parsed_updates.get("sms_sent_date") or ("sms_sent_date" in data and str(data.get("sms_sent_date", "")).strip()):

        parsed_updates["is_sms_sent"] = True







    # Enforce role-based field restrictions: everyone can only change what is related to him



    parsed_updates = filter_allowed_updates(request.user, parsed_updates)



    catalog_err = validate_catalog_updates(dossier, parsed_updates)

    if catalog_err:

        return JsonResponse({"status": "error", "message": catalog_err}, status=400)



    # Sync "شماره رسمی فرم «ج»" (form_j_number) and "شماره پرسشنامه فرم ج" (form_j_questionnaire_number)

    if "form_j_number" in parsed_updates or "form_j_questionnaire_number" in parsed_updates:

        old_fn = (dossier.form_j_number or "").strip()

        old_fq = (dossier.form_j_questionnaire_number or "").strip()

        has_fn = "form_j_number" in parsed_updates

        has_fq = "form_j_questionnaire_number" in parsed_updates

        if has_fn and not has_fq:

            canonical_fj = parsed_updates["form_j_number"]

        elif has_fq and not has_fn:

            canonical_fj = parsed_updates["form_j_questionnaire_number"]

        else:

            new_fn = parsed_updates["form_j_number"]

            new_fq = parsed_updates["form_j_questionnaire_number"]

            if new_fn == new_fq:

                canonical_fj = new_fn

            elif new_fn != old_fn and new_fq == old_fq:

                canonical_fj = new_fn

            elif new_fq != old_fq and new_fn == old_fn:

                canonical_fj = new_fq

            else:

                canonical_fj = new_fq or new_fn

        parsed_updates["form_j_number"] = canonical_fj

        parsed_updates["form_j_questionnaire_number"] = canonical_fj



    # Audit log and track timestamps / confirmers for check confirmations

    now_ts = timezone.now()

    if "loan_visit_date" in parsed_updates:

        lvd = str(parsed_updates["loan_visit_date"] or "").strip()

        old_lvd = str(getattr(dossier, "loan_visit_date", "") or "").strip()

        parsed_updates["loan_visit_date"] = lvd

        parsed_updates["is_loan_visited"] = bool(lvd)

        if lvd and lvd != old_lvd:

            parsed_updates["loan_visited_by"] = actor_name

            parsed_updates["loan_visited_at"] = now_ts

        elif not lvd and old_lvd:

            parsed_updates["loan_visited_by"] = ""

            parsed_updates["loan_visited_at"] = None

    if "prep_visit_date" in parsed_updates:

        pvd = str(parsed_updates["prep_visit_date"] or "").strip()

        old_pvd = str(getattr(dossier, "prep_visit_date", "") or "").strip()

        parsed_updates["prep_visit_date"] = pvd

        parsed_updates["is_prep_visited"] = bool(pvd)

        if pvd and pvd != old_pvd:

            parsed_updates["prep_visited_by"] = actor_name

            parsed_updates["prep_visited_at"] = now_ts

        elif not pvd and old_pvd:

            parsed_updates["prep_visited_by"] = ""

            parsed_updates["prep_visited_at"] = None

    if "loan_visit_date" in parsed_updates or "prep_visit_date" in parsed_updates:

        eff_loan = parsed_updates.get("loan_visit_date", str(getattr(dossier, "loan_visit_date", "") or "").strip())

        eff_prep = parsed_updates.get("prep_visit_date", str(getattr(dossier, "prep_visit_date", "") or "").strip())

        combined_vd = eff_loan or eff_prep

        parsed_updates["visit_date"] = combined_vd

        parsed_updates["is_visited"] = bool(combined_vd)

        if combined_vd:

            if eff_loan:

                parsed_updates["visited_by"] = parsed_updates.get("loan_visited_by", getattr(dossier, "loan_visited_by", "") or actor_name)

                parsed_updates["visited_at"] = parsed_updates.get("loan_visited_at", getattr(dossier, "loan_visited_at", None) or now_ts)

            else:

                parsed_updates["visited_by"] = parsed_updates.get("prep_visited_by", getattr(dossier, "prep_visited_by", "") or actor_name)

                parsed_updates["visited_at"] = parsed_updates.get("prep_visited_at", getattr(dossier, "prep_visited_at", None) or now_ts)

        else:

            parsed_updates["visited_by"] = ""

            parsed_updates["visited_at"] = None

    elif "visit_date" in parsed_updates:

        vd = str(parsed_updates["visit_date"] or "").strip()

        old_vd = str(getattr(dossier, "visit_date", "") or "").strip()

        parsed_updates["visit_date"] = vd

        parsed_updates["is_visited"] = bool(vd)

        if vd and vd != old_vd:

            parsed_updates["visited_by"] = actor_name

            parsed_updates["visited_at"] = now_ts

        elif not vd and old_vd:

            parsed_updates["visited_by"] = ""

            parsed_updates["visited_at"] = None



    check_confirm_triplets = [

        ("is_cash_rent_confirmed", "cash_rent_confirmed_by", "cash_rent_confirmed_at", "تایید وصول نقدی اجاره عرصه"),

        ("is_preparation_checks_confirmed", "prep_checks_confirmed_by", "prep_checks_confirmed_at", "تایید دریافت و کنترل چک‌های اقساط آماده‌سازی"),

        ("is_decile_loan_confirmed", "loan_checks_confirmed_by", "loan_checks_confirmed_at", "تایید دریافت و کنترل چک‌های وام دهک"),

    ]

    for bool_field, by_field, at_field, field_title in check_confirm_triplets:

        if bool_field in parsed_updates:

            new_bool = bool(parsed_updates[bool_field])

            old_bool = bool(getattr(dossier, bool_field, False))

            if new_bool and not old_bool:

                parsed_updates[by_field] = actor_name

                parsed_updates[at_field] = now_ts

                WorkflowSignatureLog.objects.create(

                    dossier=dossier,

                    from_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

                    to_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

                    actor=actor_name,

                    role=actor_role,

                    action="CONFIRM_CHECK",

                    action_label=f"تایید چک و وصول: {field_title}",

                    signature_hash="",

                    notes=f"«{field_title}» توسط {actor_name} ({actor_role}) تایید و ثبت گردید."

                )

            elif not new_bool and old_bool:

                parsed_updates[by_field] = ""

                parsed_updates[at_field] = None

                WorkflowSignatureLog.objects.create(

                    dossier=dossier,

                    from_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

                    to_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

                    actor=actor_name,

                    role=actor_role,

                    action="UNCONFIRM_CHECK",

                    action_label=f"لغو تایید: {field_title}",

                    signature_hash="",

                    notes=f"تاییدیه «{field_title}» توسط {actor_name} ({actor_role}) لغو گردید."

                )







    # If loan promissory note is selected, delete checks
    is_loan_promissory = bool(parsed_updates.get("loan_has_promissory_note", dossier.loan_has_promissory_note))
    if is_loan_promissory:
        dossier.check_items.filter(check_type="LOAN").delete()
        dossier.check_entries_json = "[]"
        dossier.check_count = 0
        dossier.check_amount = 0
        dossier.last_check_amount = 0
        dossier.total_check_amount = 0
        parsed_updates["check_count"] = 0
        parsed_updates["total_check_amount"] = 0

    if "loan_promissory_installments" in data and isinstance(data["loan_promissory_installments"], list):
        dossier.loan_promissory_installments_json = json.dumps(data["loan_promissory_installments"], ensure_ascii=False)

    # Sync and persist Check entries list from BankCheckTracker (only if not using promissory note)
    if not is_loan_promissory and "check_entries" in data and isinstance(data["check_entries"], list) and can_user_edit_field(request.user, "check_entries_json"):



        entries_data = data["check_entries"]



        cleaned_entries = []



        total_sum = 0



        for idx, entry in enumerate(entries_data):



            c_date = str(entry.get("cash_date") or "").strip()



            c_sayadi = str(entry.get("check_sayadi_code") or "").strip()



            c_bank = str(entry.get("bank_name") or "").strip()



            try:



                c_amount = int(entry.get("check_amount") or 0)



            except (ValueError, TypeError):



                c_amount = 0



            total_sum += c_amount



            cleaned_entries.append({



                "row_number": idx + 1,



                "cash_date": c_date,



                "check_amount": c_amount,



                "check_sayadi_code": c_sayadi,



                "bank_name": c_bank,



            })



        dossier.check_entries_json = json.dumps(cleaned_entries, ensure_ascii=False)



        dossier.check_count = len(cleaned_entries)



        dossier.total_check_amount = total_sum



        if cleaned_entries:



            dossier.check_amount = cleaned_entries[0]["check_amount"]



            dossier.last_check_amount = cleaned_entries[-1]["check_amount"]



        parsed_updates["total_check_amount"] = total_sum



        parsed_updates["check_count"] = len(cleaned_entries)







        # Auto-calculate custody service fee (0.5% rounded half up from BankCheckTracker)



        fee_base = total_sum if total_sum > 0 else (dossier.decile_loan_amount or 0)



        calculated_fee = ((fee_base * 5 + 500) // 1000) if fee_base > 0 else 2000000



        dossier.check_service_fee = calculated_fee











        # Sync relational DossierCheck table for LOAN checks



        dossier.check_items.filter(check_type="LOAN").delete()



        for item in cleaned_entries:



            DossierCheck.objects.create(



                dossier=dossier,



                check_type="LOAN",



                row_number=item["row_number"],



                cash_date=item["cash_date"],



                check_amount=item["check_amount"],



                check_sayadi_code=item["check_sayadi_code"],



                bank_name=item["bank_name"],



            )







    # If prep promissory note is selected, delete prep checks
    is_prep_promissory = bool(parsed_updates.get("prep_has_promissory_note", dossier.prep_has_promissory_note))
    if is_prep_promissory:
        dossier.check_items.filter(check_type="PREPARATION").delete()
        dossier.preparation_check_entries_json = "[]"
        dossier.preparation_check_count = 0
        dossier.total_preparation_check_amount = 0
        parsed_updates["preparation_check_count"] = 0
        parsed_updates["total_preparation_check_amount"] = 0

    if "prep_promissory_installments" in data and isinstance(data["prep_promissory_installments"], list):
        dossier.prep_promissory_installments_json = json.dumps(data["prep_promissory_installments"], ensure_ascii=False)

    # Sync and persist Preparation Check entries list from tashilatCheck (only if not using promissory note)
    if not is_prep_promissory and "preparation_check_entries" in data and isinstance(data["preparation_check_entries"], list) and can_user_edit_field(request.user, "preparation_check_entries_json"):



        prep_entries_data = data["preparation_check_entries"]



        cleaned_prep_entries = []



        prep_total_sum = 0



        for idx, entry in enumerate(prep_entries_data):



            c_date = str(entry.get("cash_date") or "").strip()



            c_sayadi = str(entry.get("check_sayadi_code") or "").strip()



            c_bank = str(entry.get("bank_name") or "").strip()



            try:



                c_amount = int(entry.get("check_amount") or 0)



            except (ValueError, TypeError):



                c_amount = 0



            prep_total_sum += c_amount



            cleaned_prep_entries.append({



                "row_number": idx + 1,



                "cash_date": c_date,



                "check_amount": c_amount,



                "check_sayadi_code": c_sayadi,



                "bank_name": c_bank,



            })



        dossier.preparation_check_entries_json = json.dumps(cleaned_prep_entries, ensure_ascii=False)



        dossier.preparation_check_count = len(cleaned_prep_entries)



        dossier.total_preparation_check_amount = prep_total_sum



        parsed_updates["total_preparation_check_amount"] = prep_total_sum



        parsed_updates["preparation_check_count"] = len(cleaned_prep_entries)







        # Sync relational DossierCheck table for PREPARATION checks



        dossier.check_items.filter(check_type="PREPARATION").delete()



        for item in cleaned_prep_entries:



            DossierCheck.objects.create(



                dossier=dossier,



                check_type="PREPARATION",



                row_number=item["row_number"],



                cash_date=item["cash_date"],



                check_amount=item["check_amount"],



                check_sayadi_code=item["check_sayadi_code"],



                bank_name=item["bank_name"],



            )







    # Detect field differences and construct audit change logs



    change_logs_to_create = []



    for field, new_val in parsed_updates.items():



        old_val = getattr(dossier, field, None)







        # Normalize values for fair diff comparison



        old_repr = "" if old_val is None else str(old_val).strip()



        new_repr = "" if new_val is None else str(new_val).strip()







        # For floats/decimals, normalize precision



        if field in ["unit_area", "storage_area", "parking_area", "total_land_share", "net_unit_area", "common_area", "total_area"]:

            try:



                if old_val is not None:



                    old_repr = f"{float(old_val):.2f}"



                if new_val is not None:



                    new_repr = f"{float(new_val):.2f}"



            except (ValueError, TypeError):



                pass







        if old_repr != new_repr:



            field_label = DOSSIER_FIELD_LABELS.get(field, field)



            old_display = old_repr if old_repr != "" else "خالی"



            new_display = new_repr if new_repr != "" else "خالی"







            if isinstance(new_val, bool):



                old_display = "بله (تایید شده)" if old_val else "خیر"



                new_display = "بله (تایید شده)" if new_val else "خیر"







            log_entry = DossierFieldChangeLog(



                dossier=dossier,



                field_name=field,



                field_label=field_label,



                old_value=old_display,



                new_value=new_display,



                changed_by=actor_name,



                role=actor_role,



                stage=dossier.current_stage,



                ip_address=ip_address,



                timestamp=timezone.now()



            )



            change_logs_to_create.append(log_entry)



            setattr(dossier, field, new_val)







    if change_logs_to_create:



        DossierFieldChangeLog.objects.bulk_create(change_logs_to_create)







    dossier.save()







    recent_changes = [



        {



            "id": log.id,



            "fieldName": log.field_name,



            "fieldLabel": log.field_label,



            "oldValue": log.old_value,



            "newValue": log.new_value,



            "changedBy": log.changed_by,



            "role": log.role,



            "stage": log.stage,



            "timestamp": to_jalali_str(log.timestamp, "%Y/%m/%d %H:%M:%S"),



            "ipAddress": log.ip_address or "-"



        }



        for log in change_logs_to_create



    ]







    return JsonResponse({



        "status": "success",



        "message": f"اطلاعات با موفقیت ذخیره شد. ({len(change_logs_to_create)} مورد تغییر در تاریخچه ثبت گردید)",



        "current_stage": dossier.current_stage,



        "applicant_equity": dossier.applicant_equity,







        "total_check_amount": dossier.total_check_amount,



        "total_preparation_check_amount": dossier.total_preparation_check_amount,



        "preparation_check_count": dossier.preparation_check_count,



        "is_cash_rent_confirmed": dossier.is_cash_rent_confirmed,

        "cash_rent_confirmed_by": dossier.cash_rent_confirmed_by,

        "cash_rent_confirmed_at": dossier.cash_rent_confirmed_at_jalali,



        "is_preparation_checks_confirmed": dossier.is_preparation_checks_confirmed,

        "prep_checks_confirmed_by": dossier.prep_checks_confirmed_by,

        "prep_checks_confirmed_at": dossier.prep_checks_confirmed_at_jalali,



        "is_decile_loan_confirmed": dossier.is_decile_loan_confirmed,

        "loan_checks_confirmed_by": dossier.loan_checks_confirmed_by,

        "loan_checks_confirmed_at": dossier.loan_checks_confirmed_at_jalali,



        "new_changes": recent_changes



    })











@csrf_exempt



@transaction.atomic



def set_dossier_stage_view(request, pk):



    """



    Direct stage jumping is strictly prohibited to enforce workflow continuity.



    Stages stick to the official record until transitioned via electronic signature or formal return.



    """



    return JsonResponse({



        "status": "error",



        "message": "تغییر مستقیم مرحله بدون طی گردش کار مجاز نمی‌باشد. پرونده باید صرفاً از طریق تایید و امضای الکترونیک یا برگشت جهت اصلاح جابجا شود."



    }, status=403)











def get_stage_sign_missing_fields(dossier, stage_idx: int) -> list[str]:

    """Return Persian field/attachment labels missing before signing stage_idx."""

    idx = int(stage_idx)

    if idx == 8:

        missing = []

        if not (getattr(dossier, "registration_section", "") or "").strip():

            missing.append("ثبتی (بخش ثبتی)")

        for field_name, label in [

            ("main_plaque", "اصلی (پلاک اصلی)"),

            ("separated_plaque", "مفروز (پلاک مفروز)"),

            ("sub_plaque", "فرعی (فرعی از)"),

            ("plot_number", "قطعه (شماره قطعه)"),

        ]:

            val = getattr(dossier, field_name, None)

            if val is None or str(val).strip() == "":

                missing.append(label)

        cost_val = getattr(dossier, "base_cost_without_loan", None)

        if cost_val is None or int(cost_val) <= 0:

            missing.append("قیمت تمام‌شده بدون وام بانکی")

        return missing

    if idx == 21:

        missing = []

        if not (getattr(dossier, "lease_contract_number", "") or "").strip():

            missing.append("شماره سند قرارداد اجاره")

        if not (getattr(dossier, "lease_contract_date", "") or "").strip():

            missing.append("تاریخ قرارداد اجاره")

        if not dossier.attachments.filter(doc_type="LEASE_CONTRACT").exists():

            missing.append("اسکن سند قرارداد اجاره عرصه")

        return missing

    return []





@transaction.atomic

def execute_dossier_sign(dossier, user, notes="تایید و امضای الکترونیکی با موفقیت انجام شد.", action="SIGN", target_stage=None):

    """

    Executes a single dossier electronic signature and stage advancement.

    Shared identically between interactive GUI signing and Excel bulk signing.

    """

    if dossier.is_locked:

        return False, "این پرونده نهایی و مختومه گردیده است."



    current_idx = target_stage if target_stage is not None else dossier.current_stage



    profile = getattr(user, 'profile', None)
    from .field_permissions import is_alireza_nazari_user

    can_action = (
        user.is_superuser
        or (profile and profile.is_housing_chief)
        or (profile and profile.can_action_stage(current_idx))
        or (current_idx in (17, 18) and (is_alireza_nazari_user(user) or user.is_staff))
    )

    if not can_action:
        return False, f"دسترسی مجاز برای امضا در مرحله {current_idx} را ندارید."

    if current_idx in (17, 18):
        is_check_admin = (
            user.is_superuser
            or is_alireza_nazari_user(user)
            or (profile and (profile.is_housing_chief or profile.is_check_admin or profile.allowed_stages == "all"))
        )
        if not is_check_admin:
            return False, "امضا و تأیید نهایی مرحله چک‌ها و آماده‌سازی منحصراً در اختیار مدیر کارگزاری چک یا رئیس مسکن می‌باشد. لطفاً تنها چک‌باکس‌های تاییدیه را ثبت نمایید."

    if profile and not profile.can_sign:

        return False, "حق امضای الکترونیکی برای حساب کاربری شما فعال نیست."



    missing_fields = get_stage_sign_missing_fields(dossier, current_idx)

    if missing_fields:

        return False, (

            f"امکان تایید و امضای مرحله {current_idx} وجود ندارد؛ لطفاً ابتدا فیلدهای الزامی زیر را تکمیل نمایید: "

            + "، ".join(missing_fields)

        )



    current_role = dossier.STAGE_ROLES.get(current_idx, ("-", "-", "-"))[1]

    current_title = dossier.STAGE_ROLES.get(current_idx, ("-", "-", f"مرحله {current_idx}"))[2]



    is_red_j = (

        ("قرمز" in (dossier.applicant_form_j_status or "")) or

        ("قرمز" in (dossier.spouse_form_j_status or "")) or

        dossier.status in ["REJECTED_RED", "REJECT_RED_PENDING"]

    )

    if is_red_j and current_idx == 3:

        # Escalate Red Form J dossier to Admin / Housing Chief

        dossier.status = "REJECT_RED_PENDING"

        dossier.save()



        import hashlib, uuid

        sig_hash = "SHA256: " + hashlib.sha256(f"ESCALATE_RED:{dossier.id}:{uuid.uuid4()}".encode()).hexdigest()[:24]



        actor_name = profile.full_name if profile and profile.full_name else (user.get_full_name() or user.username)

        actor_role = profile.role_title if profile and profile.role_title else current_role



        WorkflowSignatureLog.objects.create(

            dossier=dossier,

            from_stage=f"مرحله {current_idx}: {current_title}",

            to_stage="کارتابل مدیر سامانه (بررسی فرم «ج» قرمز)",

            actor=actor_name,

            role=actor_role,

            action="ESCALATE_RED",

            action_label="ارجاع به مدیر سامانه (فرم «ج» قرمز)",

            signature_hash=sig_hash,

            notes=notes or "به دلیل قرمز بودن استعلام فرم «ج»، پرونده جهت بررسی، تعیین تکلیف و صدور ابلاغیه رد صلاحیت به مدیر سامانه ارجاع شد."

        )



        DossierFieldChangeLog.objects.create(

            dossier=dossier,

            field_name="status",

            field_label="وضعیت فرآیند",

            old_value="در جریان اقدام",

            new_value="ارجاع به مدیر سامانه (کد قرمز فرم «ج»)",

            changed_by=actor_name,

            role=actor_role,

            stage=current_idx,

            ip_address=user.username,

            timestamp=timezone.now()

        )

        return False, "پرونده به دلیل کد قرمز فرم «ج» مسدود شد و جهت بررسی به کارتابل مدیر سامانه ارجاع داده شد."



    is_out_of_order_s17_18 = (current_idx in (17, 18) and current_idx != dossier.current_stage)



    import hashlib, uuid

    sig_hash = "SHA256: " + hashlib.sha256(f"{action}:{dossier.id}:{uuid.uuid4()}".encode()).hexdigest()[:24]



    if is_out_of_order_s17_18:

        next_stage = dossier.current_stage

        log_action = action

        action_label = (

            f"امضای گروهی خارج از نوبت مرحله {current_idx}"

            if action == "SIGN_EXCEL"

            else f"تایید و امضای خارج از نوبت مرحله {current_idx}"

        )

        to_stage_str = f"تکمیل خارج از نوبت مرحله {current_idx} (پرونده در مرحله {dossier.current_stage})"

    else:

        next_stage = dossier.find_next_actionable_stage(current_idx)

        if current_idx >= 22 or next_stage >= 23:

            dossier.is_locked = True

            dossier.status = "COMPLETED"

            log_action = "ARCHIVE" if action == "SIGN" else action

            action_label = "بایگانی قطعی پرونده"

            to_stage_str = "بایگانی نهایی (مختومه)"

            dossier.current_stage = 22

        else:

            dossier.current_stage = next_stage

            dossier.status = "IN_PROGRESS"

            dossier.return_reason = ""

            dossier.return_by = ""

            dossier.return_from_stage = None

            log_action = action

            action_label = "امضای گروهی از طریق اکسل" if action == "SIGN_EXCEL" else "تایید و امضای الکترونیکی"

            to_stage_str = f"مرحله {next_stage}: {dossier.STAGE_ROLES.get(next_stage, ('','',f'مرحله {next_stage}'))[2]}"



    dossier.save()



    actor_name = profile.full_name if profile and profile.full_name else (user.get_full_name() or user.username)

    actor_role = profile.role_title if profile and profile.role_title else current_role



    WorkflowSignatureLog.objects.create(

        dossier=dossier,

        from_stage=f"مرحله {current_idx}: {current_title}",

        to_stage=to_stage_str,

        actor=actor_name,

        role=actor_role,

        action=log_action,

        action_label=action_label,

        signature_hash=sig_hash,

        notes=notes

    )



    # Auto-link expert profile signature to official archival slots

    if current_idx == 17:
        dossier.is_decile_loan_confirmed = True
        if not dossier.loan_checks_confirmed_at:
            dossier.loan_checks_confirmed_at = timezone.now()
        if not dossier.loan_checks_confirmed_by:
            dossier.loan_checks_confirmed_by = actor_name
        dossier.save()
    elif current_idx == 18:
        dossier.is_preparation_checks_confirmed = True
        dossier.is_cash_rent_confirmed = True
        if not dossier.prep_checks_confirmed_at:
            dossier.prep_checks_confirmed_at = timezone.now()
        if not dossier.prep_checks_confirmed_by:
            dossier.prep_checks_confirmed_by = actor_name
        dossier.save()

    target_slots = STAGE_TO_SLOTS.get(current_idx, [])
    if current_idx == 17 and not target_slots:
        target_slots = ["decile_facility"]
    elif current_idx == 18 and not target_slots:
        target_slots = ["revenue"]

    import jdatetime

    try:

        now_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")

    except Exception:

        now_jalali = timezone.now().strftime("%Y/%m/%d %H:%M")



    for slot_key in target_slots:

        sig_obj, _ = DossierSignature.objects.get_or_create(dossier=dossier, slot_key=slot_key)

        sig_obj.signer_name = actor_name

        sig_obj.signer_title = actor_role

        sig_obj.signed_date = now_jalali

        sig_obj.uploaded_by = user.username

        if profile and profile.signature_image:

            sig_obj.signature_image = profile.signature_image

        sig_obj.save()



    return True, next_stage





@login_required(login_url='login')

@require_POST

@transaction.atomic

def electronic_sign_action(request, pk):

    """Interactive electronic signature. Uses the same logic as Excel group signing."""

    dossier = HousingDossier.objects.select_for_update().filter(
        models.Q(archive_number=pk) | models.Q(id=pk)
    ).first()

    if not dossier:
        raise Http404(f"پرونده با شناسه {pk} یافت نشد.")



    if dossier.is_locked:

        return JsonResponse(

            {"status": "error", "message": "این پرونده نهایی و مختومه گردیده است."},

            status=400,

        )



    try:

        body_data = json.loads(request.body.decode("utf-8")) if request.body else {}

    except Exception:

        body_data = {}

    notes = (

        body_data.get("notes")

        or request.POST.get("notes")

        or "تایید و امضای الکترونیکی با موفقیت انجام شد."

    )

    raw_target = body_data.get("target_stage") or request.POST.get("target_stage")

    target_stage = None

    if raw_target not in (None, ""):

        try:

            parsed_target = int(raw_target)

            if parsed_target in (17, 18):

                target_stage = parsed_target

        except (TypeError, ValueError):

            pass



    prev_stage = dossier.current_stage

    ok, result = execute_dossier_sign(dossier, request.user, notes=notes, target_stage=target_stage)

    if not ok:

        status_code = 400 if "فیلدهای الزامی" in str(result) else 403

        return JsonResponse({"status": "error", "message": result}, status=status_code)



    profile = getattr(request.user, "profile", None)

    is_full_admin = (

        request.user.is_superuser

        or request.user.is_staff

        or bool(profile and (profile.is_housing_chief or profile.allowed_stages == "all"))

    )

    can_access_next = (

        is_full_admin

        or can_user_manage_stage17_18_tracking(request.user)

        or bool(profile and profile.can_action_stage(dossier.current_stage))

    )



    if can_access_next:

        redirect_url = reverse("dossier_detail", kwargs={"pk": dossier.url_pk})

    else:

        redirect_url = reverse("dossier_list")

        try:

            if dossier.is_locked:

                messages.success(request, f"پرونده #{dossier.archive_number or dossier.id} تایید و به بایگانی نهایی منتقل گردید.")

            elif prev_stage == 7 and dossier.current_stage >= 8:

                messages.success(

                    request,

                    f"امضای مرحله ۷ برای «{dossier.full_name}» ثبت شد — شماره بایگانی رسمی پرونده: {dossier.archive_number} (ارسال به مرحله {dossier.current_stage}).",

                )

            else:

                messages.success(

                    request,

                    f"پرونده #{dossier.archive_number or dossier.id} با موفقیت به مرحله {dossier.current_stage} ({dossier.current_stage_title}) ارسال گردید.",

                )

        except Exception:

            pass



    if request.headers.get("HX-Request"):

        return redirect(redirect_url)



    last_log = dossier.audit_logs.order_by("-timestamp").first()



    if dossier.status == "REJECT_RED_PENDING":

        msg = f"پرونده #{dossier.archive_number or dossier.id} به دلیل کد قرمز فرم «ج» با موفقیت به کارتابل مدیر سامانه ارجاع داده شد."

        try:

            messages.warning(request, msg)

        except Exception:

            pass

        return JsonResponse({

            "status": "success",

            "prev_stage": prev_stage,

            "new_stage": dossier.current_stage,

            "archive_number": dossier.archive_number,

            "full_name": dossier.full_name,

            "national_id": dossier.national_id,

            "dossier_status": dossier.status,

            "is_locked": dossier.is_locked,

            "hash": last_log.signature_hash if last_log else "",

            "redirect_url": reverse("dossier_list"),

            "message": msg,

        })



    return JsonResponse({

        "status": "success",

        "prev_stage": prev_stage,

        "new_stage": dossier.current_stage,

        "archive_number": dossier.archive_number,

        "full_name": dossier.full_name,

        "national_id": dossier.national_id,

        "is_locked": dossier.is_locked,

        "hash": last_log.signature_hash if last_log else "",

        "redirect_url": redirect_url,

        "message": (

            f"امضای مرحله ۷ ثبت شد. شماره بایگانی پرونده: {dossier.archive_number}"

            if prev_stage == 7 and dossier.current_stage >= 8

            else (

                f"امضای خارج از نوبت مرحله {target_stage} ثبت شد (پرونده در مرحله {dossier.current_stage} باقی ماند)."

                if target_stage in (17, 18) and target_stage != prev_stage

                else f"پرونده با موفقیت به مرحله {dossier.current_stage} منتقل گردید."

            )

        ),

    })





@csrf_exempt



@transaction.atomic



def return_stage_action(request, pk):



    """



    Handles backward routing / rejection for correction (select_for_update).



    Supports all 21 stages: any stage > 1 can return to any prior stage >= 1.



    Enforces role-based permissions unless user is Superadmin or Housing Chief.



    """



    if request.method != "POST":



        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")







    dossier = HousingDossier.objects.select_for_update().filter(
        models.Q(archive_number=pk) | models.Q(id=pk)
    ).first()

    if not dossier:
        raise Http404(f"پرونده با شناسه {pk} یافت نشد.")







    # Permission check for active stage



    profile = getattr(request.user, 'profile', None)



    is_chief_or_admin = request.user.is_superuser or (profile and profile.is_housing_chief)



    user_can_action = is_chief_or_admin or (profile and (profile.can_action_stage(dossier.current_stage) or profile.can_action_stage(3) or profile.can_action_stage(11)))



    if not user_can_action:



        return JsonResponse({



            "status": "error",



            "message": f"شما دسترسی مجاز برای بازگردانی پرونده از مرحله {dossier.current_stage} را ندارید. این اقدام مختص «{dossier.current_role}» یا رئیس مسکن می‌باشد."



        }, status=403)







    if dossier.is_locked:



        # Admin / Chief can unlock and return rejected/red Form J dossiers for correction



        if is_chief_or_admin and (dossier.status == "REJECTED_RED" or dossier.is_red_form_j):



            dossier.is_locked = False



        else:



            return JsonResponse({"status": "error", "message": "پرونده بایگانی‌شده قابل بازگشت نیست."}, status=400)







    try:



        body_data = json.loads(request.body.decode('utf-8')) if request.body else {}



    except Exception:



        body_data = {}







    if "target_stage" in body_data:



        target_stage_val = body_data.get("target_stage")



    else:



        target_stage_val = request.POST.get("target_stage")



    if target_stage_val is None:



        return JsonResponse({"status": "error", "message": "مرحله مقصد نامعتبر است."}, status=400)



    try:



        target_stage = int(target_stage_val)



    except (TypeError, ValueError):



        return JsonResponse({"status": "error", "message": "مرحله مقصد نامعتبر است."}, status=400)







    notes = (body_data.get("notes") or request.POST.get("notes", "")).strip()



    if len(notes) < 5:



        return JsonResponse({"status": "error", "message": "ثبت توضیحات دلیل برگشت الزامی است (حداقل ۵ کاراکتر)."}, status=400)







    current_idx = dossier.current_stage







    if current_idx == 1 and target_stage == 1 and is_chief_or_admin:



        pass



    elif target_stage >= current_idx or target_stage < 1:



        return JsonResponse({"status": "error", "message": "مرحله برگشت باید از مرحله فعلی کوچکتر یا مرحله جاری جهت بازبینی باشد."}, status=400)







    current_title = dossier.current_stage_title



    current_role = dossier.current_role



    target_title = dossier.STAGE_ROLES.get(target_stage, ('','',f'مرحله {target_stage}'))[2]







    raw_stamp = f"RETURN-{dossier.archive_number or dossier.id}-{current_idx}-{target_stage}-{timezone.now().isoformat()}"



    sig_hash = "SHA256: " + hashlib.sha256(raw_stamp.encode()).hexdigest()[:24]







    if request.user.is_authenticated:



        profile = getattr(request.user, 'profile', None)



        actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



        actor_role = profile.role_title if profile and profile.role_title else current_role



    else:



        actor_name = "کارشناس بررسی و ممیزی"



        actor_role = current_role







    dossier.current_stage = target_stage



    dossier.status = "RETURNED"



    dossier.return_reason = notes



    dossier.return_by = actor_name



    dossier.return_from_stage = current_idx



    dossier.save()







    WorkflowSignatureLog.objects.create(



        dossier=dossier,



        from_stage=f"مرحله {current_idx}: {current_title}",



        to_stage=f"مرحله {target_stage}: {target_title}",



        actor=actor_name,



        role=actor_role,



        action="RETURN",



        action_label="برگشت جهت اصلاح",



        signature_hash=sig_hash,



        notes=notes



    )







    from django.urls import reverse



    can_access_target = is_chief_or_admin or bool(profile and profile.can_action_stage(target_stage))



    if can_access_target:



        redirect_url = reverse("dossier_detail", kwargs={"pk": dossier.url_pk})



    else:



        redirect_url = reverse("dossier_list")



        try:



            messages.info(request, f"پرونده #{dossier.archive_number or dossier.id} جهت اصلاح به مرحله {target_stage} ({target_title}) بازگردانده شد.")



        except Exception:



            pass







    if request.headers.get("HX-Request"):



        return redirect(redirect_url)







    return JsonResponse({



        "status": "success",



        "new_stage": dossier.current_stage,



        "dossier_status": dossier.status,



        "return_reason": dossier.return_reason,



        "return_by": dossier.return_by,



        "return_from_stage": dossier.return_from_stage,



        "hash": sig_hash,



        "redirect_url": redirect_url,



        "message": f"پرونده جهت بازبینی به مرحله {target_stage} برگشت داده شد."



    })











def lookup_preselected_unit_api(request):



    """



    Stage 1 Auto-Population endpoint: queries PreSelectedUnit table by national_id.



    """



    national_id = request.GET.get("national_id", "").strip()



    if not national_id:



        return JsonResponse({"status": "error", "message": "کد ملی الزامی است."}, status=400)







    try:



        unit = PreSelectedUnit.objects.get(national_id=national_id)



        data = {



            "status": "success",



            "first_name": unit.first_name,



            "last_name": unit.last_name,



            "full_name": unit.full_name,



            "father_name": unit.father_name,



            "birth_date": unit.birth_date,



            "applicant_phone": unit.applicant_phone or "",



            "applicant_address": getattr(unit, "applicant_address", "") or "",



            "applicant_postal_code": getattr(unit, "applicant_postal_code", "") or "",



            "applicant_landline_phone": getattr(unit, "applicant_landline_phone", "") or "",



            "applicant_id_serial": getattr(unit, "applicant_id_serial", "") or "",



            "spouse_id_serial": getattr(unit, "spouse_id_serial", "") or "",



            "selection_rank": unit.selection_rank,



            "form_j_questionnaire_number": getattr(unit, "form_j_questionnaire_number", "") or "",



            "form_j_number": getattr(unit, "form_j_questionnaire_number", "") or "",



            "computer_code": getattr(unit, "computer_code", "") or "",



            "applicant_form_j_status": unit.applicant_form_j_status,



            "applicant_form_j_directorate_status": unit.applicant_form_j_directorate_status,



            "applicant_form_j_red_description": unit.applicant_form_j_red_description,



            "spouse_first_name": unit.spouse_first_name,



            "spouse_last_name": unit.spouse_last_name,



            "spouse_full_name": unit.spouse_full_name,



            "spouse_father_name": unit.spouse_father_name,



            "spouse_national_id": unit.spouse_national_id,



            "spouse_birth_date": unit.spouse_birth_date,



            "spouse_id_number": unit.spouse_id_number,



            "spouse_birth_place": unit.spouse_birth_place,



            "spouse_form_j_status": unit.spouse_form_j_status,



            "spouse_form_j_directorate_status": unit.spouse_form_j_directorate_status,



            "spouse_form_j_red_description": unit.spouse_form_j_red_description,



            "marital_status": unit.marital_status,



            "is_married_confirmed": unit.is_married_confirmed,



            "decile": unit.decile,



            "site": unit.site.name if unit.site else "",



            "project": str(unit.project) if unit.project else "",



            "construction_type": unit.construction_type,



            "block_name": unit.block_name,



            "block_code": unit.block_code,



            "floor_number": unit.floor_number,



            "unit_number": unit.unit_number,



            "unit_code": unit.unit_code,



            "bedroom_count": unit.bedroom_count,



            "unit_direction": unit.unit_direction or ("شمالی" if is_villa_construction(unit.site, unit.construction_type) else ""),



            "net_unit_area": str(unit.net_unit_area),



            "common_area": str(unit.common_area),



            "total_area": str(unit.total_area),



            "unit_area": str(unit.unit_area),



            "storage_number": unit.storage_number,



            "storage_area": str(unit.storage_area),



            "parking_number": unit.parking_number,



            "parking_area": str(unit.parking_area),





            "base_cost_without_loan": unit.base_cost_without_loan,



            "bank_loan_amount": unit.bank_loan_amount,



            "registration_section": unit.registration_section,



            "main_plaque": unit.main_plaque,



            "separated_plaque": unit.separated_plaque,



            "sub_plaque": unit.sub_plaque,



            "plot_number": unit.plot_number,



        }



        return JsonResponse(data)











    except PreSelectedUnit.DoesNotExist:



        return JsonResponse({"status": "not_found", "message": "اطلاعاتی با این کد ملی در بانک انتخاب واحد یافت نشد."}, status=404)











@login_required(login_url='login')



def notary_letter_print_view(request, pk):



    """



    Print-ready view for Stage 19 (Notary Letter Introduction).



    """



    dossier = _get_dossier_by_pk(pk)



    return render(request, "dossiers/print_notary.html", {"dossier": dossier})











@login_required(login_url='login')



def folder_label_print_view(request, pk):



    """



    Print-ready view for Stage 7 physical folder label (لیبل پوشه پرونده).



    Displays prominent archive number, applicant info, project, unit, Form J number, and checklist.



    """



    dossier = _get_dossier_by_pk(pk)



    return render(request, "dossiers/print_folder_label.html", {"dossier": dossier})





def _find_system_browser():

    candidates = [

        r"C:\Program Files\Google\Chrome\Application\chrome.exe",

        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",

        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",

        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",

    ]

    for p in candidates:

        if os.path.exists(p):

            return p

    import shutil

    return shutil.which("chrome") or shutil.which("msedge")





def _render_html_template_to_jpg(template_name, context, nat_id, file_stem, landscape=False):

    """

    Renders Django template to HTML, then converts it to a high-quality A4 JPG

    image saved in MEDIA_ROOT/{nat_id}/{file_stem}.jpg using headless Chrome/Edge.

    Forces zero outer margins, removes toolbars, and crops exactly to the A4 sheet.

    Returns (file_name, media_url, sha256_hash).

    """

    from django.template.loader import render_to_string

    import hashlib

    import subprocess

    from PIL import Image



    nat_str = str(nat_id).strip() or "general"

    upload_dir = os.path.join(settings.MEDIA_ROOT, nat_str)

    os.makedirs(upload_dir, exist_ok=True)



    html_content = render_to_string(template_name, context)



    # Inject edge-to-edge crop style so the image is 100% the actual A4 page with NO grey/black borders and NO buttons

    if landscape:

        w_px, h_px = 1123, 794

        crop_style = """

<style id="render-img-crop">

    @page { size: A4 landscape; margin: 0; }

    html, body {

        background: #ffffff !important;

        margin: 0 !important;

        padding: 0 !important;

        display: block !important;

        width: 1123px !important;

        height: 794px !important;

        min-height: 794px !important;

        overflow: hidden !important;

    }

    .sheet-container, .sheet-a4-landscape, .sheet, .print-paper {

        width: 1123px !important;

        height: 794px !important;

        min-height: 794px !important;

        margin: 0 !important;

        padding: 6mm 10mm !important;

        box-sizing: border-box !important;

        box-shadow: none !important;

        border: none !important;

    }

    .no-print, .no-print-toolbar, .top-action-bar-print {

        display: none !important;

    }

</style>

"""

    else:

        w_px, h_px = 794, 1123

        crop_style = """

<style id="render-img-crop">

    @page { size: A4; margin: 0; }

    html, body {

        background: #ffffff !important;

        margin: 0 !important;

        padding: 0 !important;

        display: block !important;

        width: 794px !important;

        height: 1123px !important;

        min-height: 1123px !important;

        overflow: hidden !important;

    }

    .print-paper, .sheet {

        width: 794px !important;

        height: 1123px !important;

        min-height: 1123px !important;

        margin: 0 !important;

        padding: 8mm 10mm !important;

        box-sizing: border-box !important;

        box-shadow: none !important;

        border: none !important;

    }

    .frame {

        height: 100% !important;

        min-height: 0 !important;

        box-sizing: border-box !important;

    }

    .no-print, .no-print-toolbar, .top-action-bar-print {

        display: none !important;

    }

</style>

"""

    if "</head>" in html_content:

        html_content = html_content.replace("</head>", f"{crop_style}</head>")

    else:

        html_content = f"{crop_style}{html_content}"



    html_path = os.path.join(upload_dir, f"{file_stem}.html")

    with open(html_path, "w", encoding="utf-8") as f:

        f.write(html_content)



    browser_exe = _find_system_browser()

    if browser_exe:

        temp_png = os.path.join(upload_dir, f"temp_{file_stem}.png")

        target_jpg = os.path.join(upload_dir, f"{file_stem}.jpg")

        cmd = [

            browser_exe,

            "--headless=new",

            "--disable-gpu",

            "--hide-scrollbars",

            "--force-device-scale-factor=1.5",

            f"--window-size={w_px},{h_px}",

            f"--screenshot={temp_png}",

            f"file:///{os.path.abspath(html_path).replace(os.sep, '/')}"

        ]

        try:

            res = subprocess.run(cmd, capture_output=True, timeout=15)

            if res.returncode == 0 and os.path.exists(temp_png):

                im = Image.open(temp_png).convert("RGB")

                im.save(target_jpg, "JPEG", quality=92)

                try:

                    os.remove(temp_png)

                except OSError:

                    pass



                with open(target_jpg, "rb") as f_img:

                    raw_hash = hashlib.sha256(f_img.read()).hexdigest()[:24]



                file_name = f"{file_stem}.jpg"

                preview_url = f"{settings.MEDIA_URL}{nat_str}/{file_name}"

                return file_name, preview_url, f"SHA256: {raw_hash}"

        except Exception as e:

            logger.warning(f"Headless browser render to JPG failed: {e}")



    # Fallback to HTML

    with open(html_path, "rb") as f_html:

        raw_hash = hashlib.sha256(f_html.read()).hexdigest()[:24]

    file_name = f"{file_stem}.html"

    preview_url = f"{settings.MEDIA_URL}{nat_str}/{file_name}"

    return file_name, preview_url, f"SHA256: {raw_hash}"





def num_to_persian_words(num):
    if not num or num == 0:
        return 'صفر'
    num = int(num)
    ykan = ['', 'یک', 'دو', 'سه', 'چهار', 'پنج', 'شش', 'هفت', 'هشت', 'نه']
    dahgan = ['', 'ده', 'بیست', 'سی', 'چهل', 'پنجاه', 'شصت', 'هفتاد', 'هشتاد', 'نود']
    dahyek = ['ده', 'یازده', 'دوازده', 'سیزده', 'چهارده', 'پانزده', 'شانزده', 'هفده', 'هجده', 'نوزده']
    sadgan = ['', 'صد', 'دویست', 'سیصد', 'چهارصد', 'پانصد', 'ششصد', 'هفتصد', 'هشتصد', 'نهصد']
    bakhsh = ['', 'هزار', 'میلیون', 'میلیارد', 'تریلیون']

    def three_digits_to_words(n):
        c = n // 100
        d = (n % 100) // 10
        y = n % 10
        parts = []
        if c > 0:
            parts.append(sadgan[c])
        if d == 1:
            parts.append(dahyek[y])
        else:
            if d > 0:
                parts.append(dahgan[d])
            if y > 0:
                parts.append(ykan[y])
        return ' و '.join(parts)

    parts = []
    step = 0
    while num > 0:
        remainder = num % 1000
        if remainder > 0:
            word = three_digits_to_words(remainder)
            if step > 0:
                word += ' ' + bakhsh[step]
            parts.insert(0, word)
        num //= 1000
        step += 1
    return ' و '.join(parts)


@login_required(login_url='login')
def dossier_print_promissory_commitment_view(request, pk):
    """
    Print-ready view for official commitment letter and promissory note installment agreement.
    Auto-filled based on applicant identity, project, block, unit, promissory note and auto-installments.
    """
    dossier = _get_dossier_by_pk(pk)
    promissory_type = request.GET.get("type", "loan").lower()
    is_prep = promissory_type in ("prep", "preparation", "amadesazi", "18")

    try:
        import jdatetime
        today_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d")
    except Exception:
        today_jalali = timezone.now().strftime("%Y/%m/%d")

    def _add_jalali_months(jdate_obj, months):
        total_m = (jdate_obj.month - 1) + months
        ny = jdate_obj.year + (total_m // 12)
        nm = (total_m % 12) + 1
        max_d = 31 if nm <= 6 else (30 if nm <= 11 else (30 if jdatetime.date(ny, 1, 1).isleap() else 29))
        nd = min(jdate_obj.day, max_d)
        return jdatetime.date(ny, nm, nd)

    save_needed = False
    if is_prep:
        type_title = "اقساط غیرنقدی آماده‌سازی واحد مسکونی"
        promissory_number = dossier.prep_promissory_number or request.GET.get("num", "")
        # Resolve promissory amount with cascaded fallbacks
        promissory_amount = (
            int(request.GET.get("amount") or 0)
            or dossier.prep_promissory_amount
            or dossier.non_cash_preparation_amount
            or dossier.total_preparation_check_amount
            or int(round((dossier.preparation_cost or 0) * 0.8))
            or 0
        )
        promissory_date = dossier.prep_promissory_date or today_jalali
        commitment_number = dossier.prep_commitment_number
        commitment_date = dossier.prep_commitment_date
        installments = dossier.get_prep_promissory_installments()
    else:
        type_title = "تسهیلات وام دهک مسکن"
        promissory_number = dossier.loan_promissory_number or request.GET.get("num", "")
        # Resolve promissory amount with cascaded fallbacks
        promissory_amount = (
            int(request.GET.get("amount") or 0)
            or dossier.loan_promissory_amount
            or dossier.decile_loan_amount
            or dossier.total_check_amount
            or 0
        )
        promissory_date = dossier.loan_promissory_date or today_jalali
        commitment_number = dossier.commitment_number
        commitment_date = dossier.commitment_date
        installments = dossier.get_loan_promissory_installments()

    # Check if installments already exist and have positive amounts
    has_valid_installments = installments and any((r.get("amount") or r.get("check_amount") or 0) > 0 for r in installments)

    # If installments list is empty or has all 0s, auto-generate fallback rows based on promissory_amount
    if not has_valid_installments and promissory_amount > 0:
        count = 3 if is_prep else 4
        base_amt = promissory_amount // count
        last_amt = promissory_amount - (base_amt * (count - 1))
        installments = []
        try:
            import jdatetime
            cur_jdate = jdatetime.date.today()
        except Exception:
            cur_jdate = None

        for i in range(count):
            amt = last_amt if i == count - 1 else base_amt
            if cur_jdate:
                step = (i + 1) * 6 if is_prep else (i + 1) * 12
                d_due = _add_jalali_months(cur_jdate, step)
                due_date_str = d_due.strftime("%Y/%m/%d")
            else:
                due_date_str = f"سررسید قسط {i + 1}"
            installments.append({
                "row_number": i + 1,
                "due_date": due_date_str,
                "amount": amt,
                "amount_toman": amt // 10,
            })

        if is_prep:
            dossier.prep_promissory_installments_json = json.dumps(installments, ensure_ascii=False)
            if not dossier.prep_promissory_amount:
                dossier.prep_promissory_amount = promissory_amount
            save_needed = True
        else:
            dossier.loan_promissory_installments_json = json.dumps(installments, ensure_ascii=False)
            if not dossier.loan_promissory_amount:
                dossier.loan_promissory_amount = promissory_amount
            save_needed = True

        if save_needed:
            try:
                uf = ["prep_promissory_installments_json", "prep_promissory_amount"] if is_prep else ["loan_promissory_installments_json", "loan_promissory_amount"]
                dossier.save(update_fields=uf)
            except Exception:
                pass
    else:
        for idx, row in enumerate(installments):
            amt = int(row.get("amount") or row.get("check_amount") or 0)
            row["amount"] = amt
            row["amount_toman"] = amt // 10
            row["due_date"] = row.get("due_date") or row.get("cash_date") or ""
            if "row_number" not in row:
                row["row_number"] = idx + 1

    total_installments = sum(r["amount"] for r in installments) if installments else promissory_amount
    if promissory_amount == 0 and total_installments > 0:
        promissory_amount = total_installments

    promissory_amount_words = num_to_persian_words(promissory_amount)
    officer_name = request.user.get_full_name() or request.user.username

    context = {
        "dossier": dossier,
        "type_title": type_title,
        "promissory_type": "prep" if is_prep else "loan",
        "promissory_number": promissory_number,
        "promissory_amount": promissory_amount,
        "promissory_amount_words": promissory_amount_words,
        "promissory_date": promissory_date,
        "commitment_number": commitment_number,
        "commitment_date": commitment_date,
        "installments": installments,
        "total_installments_amount": total_installments,
        "total_installments_toman": total_installments // 10,
        "today_jalali": today_jalali,
        "officer_name": officer_name,
    }

    return render(request, "dossiers/print_promissory_commitment.html", context)


@login_required(login_url='login')

def dossier_print_affidavit_view(request, pk):

    """

    Print-ready view for اقرار نامه (Affidavit / Commitment letter).

    Auto-filled based on applicant identity, project, block, and unit.

    Also automatically archives a copy into the scan album.

    """

    dossier = _get_dossier_by_pk(pk)

    try:

        import jdatetime

        today_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d")

    except Exception:

        today_jalali = timezone.now().strftime("%Y/%m/%d")



    nat_id = dossier.national_id or dossier.archive_number

    file_stem = f"{nat_id}_affidavit"

    context = {

        "dossier": dossier,

        "today_jalali": today_jalali,

    }



    # Automatically archive image copy into the scan album

    doc_code = "AFFIDAVIT"

    title = f"اسکن اقرارنامه - {nat_id}"

    file_name, preview_url, file_sha = _render_html_template_to_jpg(

        "dossiers/print_affidavit.html", context, nat_id, file_stem

    )

    dossier.has_affidavit = True

    dossier.save(update_fields=["has_affidavit"])



    att = dossier.attachments.filter(doc_type=doc_code).first()

    if not att:

        DossierAttachment.objects.create(

            dossier=dossier,

            stage=8 if dossier.current_stage >= 8 else dossier.current_stage,

            doc_type=doc_code,

            title=title,

            file_name=file_name,

            file_sha256=file_sha,

            uploaded_by=request.user.get_full_name() or request.user.username,

            uploaded_by_user=request.user if request.user.is_authenticated else None,

            preview_url=preview_url

        )

    else:

        if att.preview_url != preview_url or att.file_name != file_name or att.title != title:

            att.title = title

            att.file_name = file_name

            att.preview_url = preview_url

            att.file_sha256 = file_sha

            att.save(update_fields=["title", "file_name", "preview_url", "file_sha256"])



    return render(request, "dossiers/print_affidavit.html", context)





@login_required(login_url='login')

def dossier_print_info_form_view(request, pk):

    """

    Print-ready view for فرم اطلاعات متقاضی، همسر و محل سکونت.

    Auto-filled based on dossier and project details.

    Also automatically archives a copy into the scan album.

    """

    dossier = _get_dossier_by_pk(pk)

    try:

        import jdatetime

        today_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d")

    except Exception:

        today_jalali = timezone.now().strftime("%Y/%m/%d")



    total_units = "-"

    if dossier.project:

        p = Project.objects.filter(name=dossier.project).first()

        if p:

            total_units = str(p.total_units)



    nat_id = dossier.national_id or dossier.archive_number

    file_stem = f"{nat_id}_info_form"

    context = {

        "dossier": dossier,

        "today_jalali": today_jalali,

        "project_total_units": total_units,

    }



    # Automatically archive image copy into the scan album

    doc_code = "INFO_FORM"

    title = f"اسکن فرم اطلاعات - {nat_id}"

    file_name, preview_url, file_sha = _render_html_template_to_jpg(

        "dossiers/print_info_form.html", context, nat_id, file_stem

    )

    dossier.has_info_form = True

    dossier.save(update_fields=["has_info_form"])



    att = dossier.attachments.filter(doc_type=doc_code).first()

    if not att:

        DossierAttachment.objects.create(

            dossier=dossier,

            stage=8 if dossier.current_stage >= 8 else dossier.current_stage,

            doc_type=doc_code,

            title=title,

            file_name=file_name,

            file_sha256=file_sha,

            uploaded_by=request.user.get_full_name() or request.user.username,

            uploaded_by_user=request.user if request.user.is_authenticated else None,

            preview_url=preview_url

        )

    else:

        if att.preview_url != preview_url or att.file_name != file_name or att.title != title:

            att.title = title

            att.file_name = file_name

            att.preview_url = preview_url

            att.file_sha256 = file_sha

            att.save(update_fields=["title", "file_name", "preview_url", "file_sha256"])



    return render(request, "dossiers/print_info_form.html", context)





@login_required(login_url='login')

def generate_and_archive_doc_view(request, pk, doc_type):

    """

    Generates and adds اقرارنامه or فرم اطلاعات to the scan album (DossierAttachment),

    updates the stage 7/8 checklist checkbox on the dossier, logs the action,

    and returns JSON with the print/preview URL.

    """

    if request.method != "POST":

        return JsonResponse({"status": "error", "message": "متد غیرمجاز است."}, status=405)



    dossier = _get_dossier_by_pk(pk)

    profile = getattr(request.user, 'profile', None)

    uploader_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



    doc_type_clean = (doc_type or "").strip().lower()

    target_stage = 8 if dossier.current_stage >= 8 else dossier.current_stage

    nat_id = dossier.national_id or dossier.archive_number



    try:

        import jdatetime

        today_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d")

    except Exception:

        today_jalali = timezone.now().strftime("%Y/%m/%d")



    if doc_type_clean in ("affidavit", "iqrar"):

        doc_code = "AFFIDAVIT"

        title = f"اسکن اقرارنامه - {nat_id}"

        file_stem = f"{nat_id}_affidavit"

        dossier.has_affidavit = True

        log_action = "تولید و ثبت اقرارنامه در آلبوم مدارک"

        context = {

            "dossier": dossier,

            "today_jalali": today_jalali,

        }

        file_name, preview_url, file_sha = _render_html_template_to_jpg(

            "dossiers/print_affidavit.html", context, nat_id, file_stem

        )

        print_url = f"/dossier/{dossier.url_pk}/print/affidavit/?auto_print=1"



    elif doc_type_clean in ("info_form", "info-form", "info"):

        doc_code = "INFO_FORM"

        title = f"اسکن فرم اطلاعات - {nat_id}"

        file_stem = f"{nat_id}_info_form"

        dossier.has_info_form = True

        log_action = "تولید و ثبت فرم اطلاعات در آلبوم مدارک"

        total_units = "-"

        if dossier.project:

            p = Project.objects.filter(name=dossier.project).first()

            if p:

                total_units = str(p.total_units)

        context = {

            "dossier": dossier,

            "today_jalali": today_jalali,

            "project_total_units": total_units,

        }

        file_name, preview_url, file_sha = _render_html_template_to_jpg(

            "dossiers/print_info_form.html", context, nat_id, file_stem

        )

        print_url = f"/dossier/{dossier.url_pk}/print/info-form/?auto_print=1"



    else:

        return JsonResponse({"status": "error", "message": "نوع مدرک نامعتبر است."}, status=400)



    dossier.save()



    att = dossier.attachments.filter(doc_type=doc_code).first()

    if att:

        att.title = title

        att.stage = target_stage

        att.file_name = file_name

        att.preview_url = preview_url

        att.file_sha256 = file_sha

        att.uploaded_by = uploader_name

        att.uploaded_by_user = request.user if request.user.is_authenticated else None

        att.save()

    else:

        att = DossierAttachment.objects.create(

            dossier=dossier,

            stage=target_stage,

            doc_type=doc_code,

            title=title,

            file_name=file_name,

            file_sha256=file_sha,

            uploaded_by=uploader_name,

            uploaded_by_user=request.user if request.user.is_authenticated else None,

            preview_url=preview_url

        )



    WorkflowSignatureLog.objects.create(

        dossier=dossier,

        from_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

        to_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

        actor=uploader_name,

        role=profile.role_title if profile and profile.role_title else "کارشناس",

        action="GENERATE_DOC",

        action_label=log_action,

        notes=f"مدرک {title} به صورت خودکار تولید و به آلبوم مدارک افزوده شد."

    )



    return JsonResponse({

        "status": "success",

        "message": f"{title} با موفقیت تولید و به آلبوم مدارک پیوست گردید.",

        "print_url": print_url,

        "preview_url": preview_url,

        "attachment": _serialize_dossier_attachment(att, user=request.user, dossier=dossier),

    })













@login_required(login_url='login')



def land_bank_print_view(request, pk):



    """



    Print-ready view for Stage 13 (Land Bank Expert - فرم مشخصات مالک، ملک و قدرالسهم).



    Rendered strictly for A4 Landscape official print.



    """



    dossier = _get_dossier_by_pk(pk)



    sig_obj = dossier.signatures.filter(slot_key="land_bank").first()







    total_share = dossier.total_land_share

    net_area = float(dossier.net_unit_area or 85.0)



    if total_share:

        total_share_display = f"{float(total_share):.2f}"

    else:

        from workflow.land_rates import get_rate, compute_land_values

        code = getattr(dossier, "renovation_code", "")

        proj = getattr(dossier, "project", "")

        plot = getattr(dossier, "plot_number", "")

        blk = getattr(dossier, "block_name", "") or getattr(dossier, "block_code", "")

        rate = get_rate(code=code, project=proj, plot=plot, block=blk)

        computed_share = None

        if rate:

            net = dossier.net_unit_area or dossier.unit_area or 0

            storage = dossier.storage_area or 0

            parking = dossier.parking_area or 0

            vals = compute_land_values(net, storage, parking, rate)

            computed_share = vals.get("total_land_share")



        if computed_share:

            total_share_display = f"{float(computed_share):.2f}"

        elif net_area:

            total_share_display = f"{net_area * 0.96:.2f}"

        else:

            total_share_display = "-"



    rent_amount = None

    if dossier.current_year_rent and dossier.current_year_rent > 0:

        rent_amount = f"{dossier.current_year_rent:,}"

    elif dossier.past_years_rent and dossier.past_years_rent > 0:

        rent_amount = f"{dossier.past_years_rent:,}"



    prep_amount = None

    if dossier.preparation_cost and dossier.preparation_cost > 0:

        prep_amount = f"{dossier.preparation_cost:,}"



    context = {

        "dossier": dossier,

        "sig_obj": sig_obj,

        "land_share_arce": total_share_display,

        "land_share_commons": "-",

        "total_share_display": total_share_display,

        "rent_amount": rent_amount,

        "prep_amount": prep_amount,



        "auto_print": request.GET.get("auto_print") == "1",



    }



    # Auto-archive land bank deed print document to dossier attachments

    auto_archive = request.GET.get('auto_archive', '1') == '1'

    if auto_archive:

        nat_id = dossier.national_id or dossier.archive_number

        title = f"اسکن سند عرصه - {nat_id}"

        file_stem = f"{nat_id}_arse"

        file_name, preview_url, file_sha = _render_html_template_to_jpg(

            "dossiers/print_land_bank.html", context, nat_id, file_stem, landscape=True

        )



        att = dossier.attachments.filter(doc_type="TITLE_DEED").first()

        if not att:

            uploader_name = "متصدی چاپ سند عرصه"

            if request.user and request.user.is_authenticated:

                profile = getattr(request.user, 'profile', None)

                uploader_name = (profile and profile.full_name) or request.user.get_full_name() or request.user.username

            DossierAttachment.objects.create(

                dossier=dossier,

                stage=13,

                doc_type="TITLE_DEED",

                title=title,

                file_name=file_name,

                file_sha256=file_sha,

                uploaded_by=uploader_name,

                uploaded_by_user=request.user if request.user.is_authenticated else None,

                preview_url=preview_url,

            )

            dossier.is_land_deed_confirmed = True

            dossier.save(update_fields=['is_land_deed_confirmed'])

        else:

            if att.preview_url != preview_url or att.file_name != file_name or att.title != title:

                att.title = title

                att.file_name = file_name

                att.preview_url = preview_url

                att.file_sha256 = file_sha

                att.save(update_fields=['title', 'file_name', 'preview_url', 'file_sha256'])



    return render(request, "dossiers/print_land_bank.html", context)











def get_dossier_signatures_summary(dossier):



    """Returns (signatures_map, signed_count). Read-only: never writes to the DB."""



    import jdatetime



    # Rule: Only sign papers after مرحله 7 (stages >= 8).

    # Before مرحله 7, no one signs anything on papers; just record their log.

    if not dossier.is_locked and dossier.current_stage <= 7:

        return {}, 0



    sigs = {s.slot_key: s for s in dossier.signatures.all()}



    logs = list(dossier.audit_logs.filter(action__in=["SIGN", "SIGN_EXCEL", "APPROVE", "ARCHIVE"]).order_by("timestamp"))







    actors = {l.actor for l in logs}



    profiles = {p.full_name: p for p in UserProfile.objects.filter(full_name__in=actors)}



    for u in User.objects.filter(username__in=actors - set(profiles)).select_related("profile"):



        p = getattr(u, "profile", None)



        if p:



            profiles[u.username] = p







    for log in logs:



        m = re.search(r'مرحله\s+(\d+)', log.from_stage)



        if not m:



            continue



        stage_num = int(m.group(1))



        # Before stage 8, no one signs papers; audit log only!

        if stage_num <= 7:

            continue



        try:

            local_ts = timezone.localtime(log.timestamp) if timezone.is_aware(log.timestamp) else log.timestamp

            date_str = jdatetime.datetime.fromgregorian(datetime=local_ts).strftime("%Y/%m/%d - %H:%M")

        except Exception:

            date_str = log.timestamp.strftime("%Y/%m/%d - %H:%M")



        prof = profiles.get(log.actor)



        prof_img = prof.signature_image if prof and prof.signature_image else None







        for slot_key in STAGE_TO_SLOTS.get(stage_num, []):



            sig = sigs.get(slot_key)



            if sig is None:



                sigs[slot_key] = DossierSignature(



                    dossier=dossier, slot_key=slot_key, signer_name=log.actor,



                    signer_title=log.role or "کارشناس اقدام‌کننده",



                    signed_date=date_str, signature_image=prof_img, uploaded_by=log.actor,



                )



            else:  # fill gaps in memory only



                if not sig.signed_date:



                    sig.signed_date = date_str



                if not sig.signer_name:



                    sig.signer_name = log.actor



                if not sig.signature_image and prof_img:



                    sig.signature_image = prof_img







    # Form J signature in print_summary is signed at step 10 / 11, never at step 3

    signed_stages_set = dossier.get_signed_stages_set()

    if "form_j" in sigs and 10 not in signed_stages_set and 11 not in signed_stages_set:

        sigs.pop("form_j", None)



    # Filter out signatures from stages >= dossier.current_stage unless dossier is completed/locked

    # If dossier is returned to e.g. stage 3, all signatures for stages >= 3 are wiped from print summary

    if not dossier.is_locked and dossier.current_stage < 22:

        for slot_key, slot_stages in list(SLOT_TO_STAGES.items()):

            if slot_stages and min(slot_stages) >= dossier.current_stage:

                sigs.pop(slot_key, None)



    signed_count = sum(1 for k in ARCHIVAL_SLOTS if k in sigs and sigs[k].signed_date)



    return sigs, signed_count











def _build_summary_context(request, dossier, is_word_export=False):



    import jdatetime



    signatures_map, signed_count = get_dossier_signatures_summary(dossier)



    today = jdatetime.date.today()



    return {



        "dossier": dossier,



        "signatures_map": signatures_map,



        "signed_count": signed_count,



        "today_jalali": today.strftime("%Y/%m/%d"),



        "lease_year": (dossier.land_lease_year or "").strip() or str(today.year),



        "is_word_export": is_word_export,



    }











@login_required(login_url='login')



def dossier_summary_print_view(request, pk):



    dossier = _get_dossier_by_pk(pk)



    return render(request, "dossiers/print_summary.html", _build_summary_context(request, dossier))











def _ensure_check_receipt_attachment(user, dossier, check_type="loan", scan_url=""):



    """



    Creates or retrieves the official check receipt attachment in DossierAttachment



    reflecting all check scans with official header and footer.



    """



    check_type_norm = "prep" if check_type in ("prep", "preparation", "amadesazi") else "loan"



    doc_type = "PREP_CHECK" if check_type_norm == "prep" else "LOAN_CHECK"



    type_label = "اقساط آماده‌سازی و اجاره" if check_type_norm == "prep" else "تسهیلات وام دهک"



    target_chk_stage = 16 if check_type_norm == "loan" else 17







    scans_count = dossier.attachments.filter(doc_type=doc_type).exclude(preview_url__contains="/print/checks/").count()



    nat_id = dossier.national_id or dossier.archive_number



    if scans_count > 1:



        title = f"رسید چک‌های {type_label} ({nat_id}) - {scans_count} برگ"



    elif scans_count == 1:



        title = f"رسید چک‌های {type_label} ({nat_id})"



    else:



        title = f"رسید چک‌های {type_label} ({nat_id})"







    preview_url = f"/dossier/{dossier.url_pk}/print/checks/?type={check_type_norm}&auto_archive=0"



    file_name = f"{nat_id}_{check_type_norm}_receipt.html"







    # Check if this receipt attachment already exists



    att = dossier.attachments.filter(preview_url__startswith=f"/dossier/{dossier.url_pk}/print/checks/").filter(doc_type=doc_type).first()

    if not att:

        att = dossier.attachments.filter(file_name=file_name).first()



    if att:



        updated_fields = []

        if att.title != title:

            att.title = title

            updated_fields.append('title')

        if att.file_name != file_name:

            att.file_name = file_name

            updated_fields.append('file_name')

        if updated_fields:

            att.save(update_fields=updated_fields)



        return att







    profile = getattr(user, 'profile', None) if user and user.is_authenticated else None



    if profile and profile.full_name:



        uploader_name = profile.full_name



        uploader_role = profile.role_title or "متصدی دریافت چک"



    elif user and user.is_authenticated:



        uploader_name = user.get_full_name() or user.username



        uploader_role = "متصدی دریافت چک"



    else:



        uploader_name = "متصدی ثبت و دریافت چک"



        uploader_role = "امور چک و تضامین"







    import hashlib



    raw_hash = f"{dossier.archive_number or dossier.id}-CHECK-RECEIPT-{check_type_norm}-{timezone.now().isoformat()}"



    file_sha = "SHA256: " + hashlib.sha256(raw_hash.encode('utf-8')).hexdigest()[:24]







    att = DossierAttachment.objects.create(

        dossier=dossier,

        stage=target_chk_stage,

        doc_type=doc_type,

        title=title,

        file_name=file_name,

        file_sha256=file_sha,

        uploaded_by=uploader_name,

        uploaded_by_user=user if (user and user.is_authenticated) else None,

        preview_url=preview_url,

    )







    WorkflowSignatureLog.objects.create(



        dossier=dossier,



        from_stage=f"مرحله {target_chk_stage}: دریافت چک‌های {type_label}",



        to_stage=f"مرحله {target_chk_stage}: دریافت چک‌های {type_label}",



        actor=uploader_name,



        role=uploader_role,



        action="PRINT_RECEIPT",



        action_label=f"صدور و بایگانی رسید چک‌های {type_label}",



        signature_hash=file_sha,



        notes=f"رسید رسمی تحویل چک‌های {type_label} با موفقیت صادر و به آلبوم اسناد اسکن‌شده پرونده افزوده شد."



    )



    return att











@login_required(login_url='login')



def dossier_print_checks_view(request, pk):



    """



    Print-ready official check receipt document based on print.ts from BankCheckTracker & tashilatCheck.



    Renders an A4 document with the 2-row overlay header, the check scan image in the center,



    financial summary bar, and official recipient/issuer signature boxes.



    Supports MULTIPLE check scans sequentially (each scan gets its own A4 page with header, footer & page numbering).



    """



    dossier = _get_dossier_by_pk(pk)



    check_type = request.GET.get('type', 'prep' if request.GET.get('stage') == '18' else 'loan').lower()



    check_type_norm = "prep" if check_type in ("prep", "preparation", "amadesazi") else "loan"



    doc_type = "PREP_CHECK" if check_type_norm == "prep" else "LOAN_CHECK"



    auto_archive = request.GET.get('auto_archive', '1') == '1'



    scan_url = request.GET.get('scan_url') or ""







    # Fetch all physical check scan attachments



    scans_qs = dossier.attachments.filter(doc_type=doc_type).exclude(preview_url__contains="/print/checks/").order_by("id")



    check_scans = list(scans_qs)







    if scan_url:



        has_url = any(getattr(s, 'preview_url', '') == scan_url for s in check_scans)



        if not has_url:



            check_scans.insert(0, {"preview_url": scan_url, "id": 0, "title": "اسکن بارگذاری شده"})







    if not check_scans:



        check_scans = [None]







    if auto_archive:



        first_url = check_scans[0].preview_url if hasattr(check_scans[0], 'preview_url') else (check_scans[0].get('preview_url') if isinstance(check_scans[0], dict) else "")



        _ensure_check_receipt_attachment(request.user, dossier, check_type_norm, scan_url=first_url)







    import jdatetime



    now_j = jdatetime.datetime.now().strftime("%Y/%m/%d")







    loan_checks = list(dossier.check_items.filter(check_type="LOAN").order_by("row_number", "id"))



    prep_checks = list(dossier.check_items.filter(check_type="PREPARATION").order_by("row_number", "id"))







    if not loan_checks and dossier.check_entries_json:



        try:



            loan_checks = json.loads(dossier.check_entries_json)



        except Exception:



            loan_checks = []



    if not prep_checks and dossier.preparation_check_entries_json:



        try:



            prep_checks = json.loads(dossier.preparation_check_entries_json)



        except Exception:



            prep_checks = []







    def _calc_sum(items):



        total = 0



        for item in items:



            val = getattr(item, 'check_amount', None)



            if val is None and isinstance(item, dict):



                val = item.get('check_amount', 0)



            try:



                total += int(val or 0)



            except Exception:



                pass



        return total







    total_loan_amount = dossier.total_check_amount or _calc_sum(loan_checks)



    total_prep_amount = dossier.total_preparation_check_amount or _calc_sum(prep_checks)



    # 1. متصدی (Admin who ticks the checks)

    ticker_name = ""

    ticker_date = ""

    ticker_role = "متصدی ثبت و کنترل چک"

    ticker_sig_url = None



    if check_type_norm == "prep":

        ticker_name = dossier.prep_checks_confirmed_by or dossier.cash_rent_confirmed_by

        ticker_date = dossier.prep_checks_confirmed_at_jalali or dossier.cash_rent_confirmed_at_jalali

    else:

        ticker_name = dossier.loan_checks_confirmed_by

        ticker_date = dossier.loan_checks_confirmed_at_jalali



    if not ticker_name:

        chk_sub = "آماده‌سازی" if check_type_norm == "prep" else "وام دهک"

        confirm_log = WorkflowSignatureLog.objects.filter(

            dossier=dossier,

            action="CONFIRM_CHECK"

        ).filter(

            models.Q(action_label__icontains=chk_sub) | models.Q(notes__icontains=chk_sub)

        ).order_by("-timestamp").first()

        if confirm_log:

            ticker_name = confirm_log.actor

            ticker_date = confirm_log.timestamp_jalali

            if confirm_log.role:

                ticker_role = confirm_log.role



    if ticker_name:

        ticker_user = User.objects.filter(

            models.Q(username=ticker_name) |

            models.Q(profile__full_name=ticker_name) |

            models.Q(first_name=ticker_name)

        ).select_related("profile").first()

        if ticker_user and hasattr(ticker_user, "profile"):

            if ticker_user.profile.role_title:

                ticker_role = ticker_user.profile.role_title

            if ticker_user.profile.signature_image:

                try:

                    ticker_sig_url = ticker_user.profile.signature_image.url

                except Exception:

                    pass



    def _extract_date_time_parts(val):

        if not val:

            return "", ""

        s = str(val).strip()

        m_date = re.search(r"(\d{4}/\d{1,2}/\d{1,2})", s)

        date_p = m_date.group(1) if m_date else s

        m_time = re.search(r"(\d{1,2}:\d{2})", s)

        time_p = m_time.group(1) if m_time else ""

        return date_p, time_p



    t_date_p, t_time_p = _extract_date_time_parts(ticker_date)

    motasaddi_info = {

        "name": ticker_name,

        "date": ticker_date,

        "date_part": t_date_p,

        "time_part": t_time_p,

        "role": ticker_role,

        "sig_image": ticker_sig_url,

    }



    # 2. کارگزار (Admin who signed the stage: Stage 18 for prep, Stage 17 for loan)

    target_stage_num = 18 if check_type_norm == "prep" else 17

    target_stage_fa = str(target_stage_num).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))

    stage_sig_log = WorkflowSignatureLog.objects.filter(

        dossier=dossier,

        action__in=["SIGN", "SIGN_EXCEL", "APPROVE"]

    ).filter(

        models.Q(from_stage__icontains=f"مرحله {target_stage_num}") |

        models.Q(from_stage__icontains=f"مرحله {target_stage_fa}") |

        models.Q(from_stage__startswith=f"{target_stage_num}") |

        models.Q(notes__icontains=f"مرحله {target_stage_num}")

    ).order_by("-timestamp").first()



    kargozar_name = ""

    kargozar_date = ""

    kargozar_role = "کارشناس وصول اجاره و آماده‌سازی" if check_type_norm == "prep" else "کارشناس اخذ چک تسهیلات دهک"

    kargozar_sig_url = None



    if stage_sig_log:

        kargozar_name = stage_sig_log.actor

        kargozar_date = stage_sig_log.timestamp_jalali

        if stage_sig_log.role:

            kargozar_role = stage_sig_log.role

    else:

        target_slots = ["applicant_settlement", "revenue"] if check_type_norm == "prep" else ["decile_facility"]

        dossier_sig = dossier.signatures.filter(slot_key__in=target_slots, signer_name__gt="").order_by("-id").first()

        if dossier_sig:

            kargozar_name = dossier_sig.signer_name

            kargozar_date = dossier_sig.signed_date

            if dossier_sig.signer_title:

                kargozar_role = dossier_sig.signer_title

            if dossier_sig.signature_image:

                try:

                    kargozar_sig_url = dossier_sig.signature_image.url

                except Exception:

                    pass



    # Ensure Delavari from brokerage CEO is never displayed on Stage 17/18 print

    if "دلاوری" in (kargozar_name or "") or "delavari" in (kargozar_name or "").lower():

        kargozar_name = ""

        kargozar_date = ""

        kargozar_sig_url = None



    if kargozar_name and not kargozar_sig_url:

        k_user = User.objects.filter(

            models.Q(username=kargozar_name) |

            models.Q(profile__full_name=kargozar_name) |

            models.Q(first_name=kargozar_name)

        ).select_related("profile").first()

        if k_user and hasattr(k_user, "profile"):

            if k_user.profile.signature_image:

                try:

                    kargozar_sig_url = k_user.profile.signature_image.url

                except Exception:

                    pass



    k_date_p, k_time_p = _extract_date_time_parts(kargozar_date)

    kargozar_info = {

        "name": kargozar_name,

        "date": kargozar_date,

        "date_part": k_date_p,

        "time_part": k_time_p,

        "role": kargozar_role,

        "sig_image": kargozar_sig_url,

    }



    context = {



        "dossier": dossier,



        "form_j_attachment": dossier.form_j_attachment,



        "stage_details": HousingDossier.STAGE_DETAILS,



        "check_type": check_type_norm,



        "today_jalali": now_j,



        "loan_checks": loan_checks,



        "prep_checks": prep_checks,



        "total_loan_amount": total_loan_amount,



        "total_prep_amount": total_prep_amount,



        "check_scans": check_scans,



        "total_scans": len(check_scans),



        "scan_url": scan_url,



        "motasaddi_info": motasaddi_info,



        "kargozar_info": kargozar_info,



    }



    return render(request, "dossiers/print_checks.html", context)











@login_required(login_url='login')



@csrf_exempt



def archive_check_receipt_api(request, pk):



    """



    API endpoint invoked when the user clicks 'چاپ رسید چک‌ها'.



    Registers the print receipt into DossierAttachment immediately and returns



    JSON so the Alpine frontend adds it to the Scans Album in real time without refreshing.



    """



    dossier = _get_dossier_by_pk(pk)



    try:



        data = json.loads(request.body.decode('utf-8'))



    except Exception:



        data = request.POST or {}







    check_type = data.get('type', 'loan').lower()



    scan_url = data.get('scan_url', '')



    attachment = _ensure_check_receipt_attachment(request.user, dossier, check_type, scan_url=scan_url)



    if not attachment:



        return JsonResponse({"status": "error", "message": "تصویر اسکن چک یافت نشد."}, status=400)







    return JsonResponse({

        "status": "success",

        "attachment": _serialize_dossier_attachment(attachment, user=request.user, dossier=dossier),

    })











def _begin_upload_token(dossier_id: int, upload_token: str):

    """Check idempotency cache and acquire in-flight lock for a scan upload_token."""

    if not upload_token:

        return None, None

    from django.core.cache import cache

    done_key = f"scan_upload_done_{dossier_id}_{upload_token}"

    cached_resp = cache.get(done_key)

    if cached_resp is not None:

        return JsonResponse(cached_resp), None

    inflight_key = f"scan_upload_inflight_{dossier_id}_{upload_token}"

    if not cache.add(inflight_key, True, timeout=60):

        return JsonResponse(

            {"status": "error", "message": "این بارگذاری هم‌اکنون در حال پردازش است؛ لطفاً چند لحظه منتظر بمانید."},

            status=409,

        ), None

    return None, inflight_key





def _finish_upload_token(dossier_id: int, upload_token: str, payload: dict):

    """Cache completed scan upload payload so retries/double-clicks return the same attachments."""

    if not upload_token:

        return

    from django.core.cache import cache

    cache.set(f"scan_upload_done_{dossier_id}_{upload_token}", payload, timeout=180)





def _release_upload_token(inflight_key: str | None):

    if not inflight_key:

        return

    from django.core.cache import cache

    cache.delete(inflight_key)





@login_required(login_url='login')

@csrf_exempt



def upload_check_scan_and_create_receipt_view(request, pk):



    """



    Endpoint that handles single or multiple check scans (upload or existing),



    attaches the official Header & Footer according to print.ts,



    saves the scans and the official check receipt in DossierAttachment,



    and returns JSON with the created attachments and the print URL.



    """



    dossier = _get_dossier_by_pk(pk)



    check_type = request.POST.get('check_type', 'loan').lower()



    check_type_norm = "prep" if check_type in ("prep", "preparation", "amadesazi") else "loan"



    doc_type = "PREP_CHECK" if check_type_norm == "prep" else "LOAN_CHECK"



    type_label = "اقساط آماده‌سازی و اجاره" if check_type_norm == "prep" else "تسهیلات وام دهک"



    target_chk_stage = 16 if check_type_norm == "loan" else 17







    profile = getattr(request.user, 'profile', None) if request.user and request.user.is_authenticated else None



    if profile and profile.full_name:



        uploader_name = profile.full_name



        uploader_role = profile.role_title or "متصدی دریافت چک"



    elif request.user and request.user.is_authenticated:



        uploader_name = request.user.get_full_name() or request.user.username



        uploader_role = "متصدی دریافت چک"



    else:



        uploader_name = "متصدی ثبت و دریافت چک"



        uploader_role = "امور چک و تضامین"







    # Support multiple files (files list or single file)



    uploaded_files = request.FILES.getlist('files')



    if not uploaded_files:



        uploaded_files = request.FILES.getlist('file')



    if not uploaded_files and request.FILES.get('file'):



        uploaded_files = [request.FILES.get('file')]







    created_attachments = []



    import time



    import hashlib







    upload_token = (request.POST.get("upload_token") or "").strip()[:64]

    cached_resp, inflight_key = _begin_upload_token(dossier.id, upload_token)

    if cached_resp is not None:

        return cached_resp

    try:

        nat_id = dossier.national_id or "general"



        upload_dir = os.path.join(settings.MEDIA_ROOT, nat_id, "check_scans")



        os.makedirs(upload_dir, exist_ok=True)







        # Count existing physical scans for this doc_type



        existing_count = dossier.attachments.filter(doc_type=doc_type).exclude(preview_url__contains="/print/checks/").count()







        for idx, file_obj in enumerate(uploaded_files):



            page_num = existing_count + idx + 1



            raw_name = os.path.basename(file_obj.name)



            _, ext = os.path.splitext(raw_name)



            clean_ext = (ext or ".jpg").lower()



            if check_type_norm == "prep":



                clean_name = f"{nat_id}_prep_check_{page_num}{clean_ext}"



                scan_title = f"چک آماده‌سازی ({nat_id}) - برگه {page_num}"



            else:



                clean_name = f"{nat_id}_loan_check_{page_num}{clean_ext}"



                scan_title = f"چک تسهیلات دهک ({nat_id}) - برگه {page_num}"



            save_path = os.path.join(upload_dir, clean_name)



            with open(save_path, 'wb+') as destination:



                for chunk in file_obj.chunks():



                    destination.write(chunk)



            saved_url = f"{settings.MEDIA_URL}{nat_id}/check_scans/{clean_name}"



            file_sha = "SHA256: " + hashlib.sha256(f"{dossier.archive_number or dossier.id}-{clean_name}-{idx}-{timezone.now().isoformat()}".encode('utf-8')).hexdigest()[:24]



            scan_att = DossierAttachment.objects.create(



                dossier=dossier,



                stage=target_chk_stage,



                doc_type=doc_type,



                title=scan_title,



                file_name=clean_name,



                file_sha256=file_sha,



                uploaded_by=uploader_name,

                uploaded_by_user=request.user if request.user.is_authenticated else None,

                preview_url=saved_url



            )



            created_attachments.append(scan_att)







        # Total check scans available after this upload



        all_check_scans = list(dossier.attachments.filter(doc_type=doc_type).exclude(preview_url__contains="/print/checks/").order_by("id"))



        total_scans_count = len(all_check_scans)







        # Generate or update the official checks receipt attachment



        if total_scans_count > 1:



            receipt_title = f"رسید رسمی و برگه تحویل چک‌های {type_label} ({total_scans_count} برگ اسکن با سربرگ و امضاء)"



        elif total_scans_count == 1:



            receipt_title = f"رسید رسمی و برگه تحویل چک‌های {type_label} (با تصویر اسکن)"



        else:



            receipt_title = f"رسید رسمی و برگه تحویل چک‌های {type_label}"







        receipt_filename = f"check_receipt_{dossier.archive_number or dossier.id}_{check_type_norm}.html"



        receipt_hash = "SHA256: " + hashlib.sha256(f"{dossier.archive_number or dossier.id}-RECEIPT-{check_type_norm}-{timezone.now().isoformat()}".encode('utf-8')).hexdigest()[:24]



    



        preview_query = f"?type={check_type_norm}&auto_archive=0"



        print_preview_url = f"/dossier/{dossier.url_pk}/print/checks/{preview_query}"







        receipt_att = dossier.attachments.filter(preview_url__startswith=f"/dossier/{dossier.url_pk}/print/checks/").filter(doc_type=doc_type).first()



        if receipt_att:



            receipt_att.title = receipt_title



            receipt_att.stage = target_chk_stage



            receipt_att.file_name = receipt_filename



            receipt_att.file_sha256 = receipt_hash



            receipt_att.preview_url = print_preview_url



            receipt_att.save()



        else:



            receipt_att = DossierAttachment.objects.create(



                dossier=dossier,



                stage=target_chk_stage,



                doc_type=doc_type,



                title=receipt_title,



                file_name=receipt_filename,



                file_sha256=receipt_hash,



                uploaded_by=uploader_name,

                uploaded_by_user=request.user if request.user.is_authenticated else None,

                preview_url=print_preview_url



            )







        scan_label_count = len(created_attachments) if created_attachments else total_scans_count



        WorkflowSignatureLog.objects.create(



            dossier=dossier,



            from_stage=f"مرحله {target_chk_stage}: دریافت چک‌های {type_label}",



            to_stage=f"مرحله {target_chk_stage}: دریافت چک‌های {type_label}",



            actor=uploader_name,



            role=uploader_role,



            action="SUBMIT_AND_PRINT",



            action_label=f"بارگذاری اسکن و صدور رسید چک‌های {type_label}",



            signature_hash=receipt_hash,



            notes=f"تعداد {scan_label_count} برگ اسکن چک‌های {type_label} ثبت گردید. سربرگ متمرکز اطلاعات، خلاصه مالی و کادر امضاء بر روی کلیه صفحات اعمال شد."



        )







        client_ip = request.META.get('REMOTE_ADDR')



        for att_item in created_attachments:



            DossierFieldChangeLog.objects.create(



                dossier=dossier,



                field_name="attachment",



                field_label=f"بارگذاری اسکن اصل چک {type_label}",



                old_value="-",



                new_value=f"{att_item.title} ({att_item.file_name})",



                changed_by=uploader_name,



                role=uploader_role,



                stage=target_chk_stage,



                ip_address=client_ip



            )







        print_url = f"/dossier/{dossier.url_pk}/print/checks/{preview_query}&auto_print=1"







        def _serialize_att(att):

            if not att:

                return None

            return _serialize_dossier_attachment(

                att,

                user=request.user,

                dossier=dossier,

                immutable=bool(att.preview_url.startswith("/print/")),

                include_extended=True,

            )







        serialized_scans = [_serialize_att(a) for a in created_attachments]



        serialized_receipt = _serialize_att(receipt_att)







        resp_payload = {



            "status": "success",



            "attachments": serialized_scans + ([serialized_receipt] if serialized_receipt else []),



            "attachment": serialized_receipt,



            "scan_count": total_scans_count,



            "print_url": print_url



        }

        _finish_upload_token(dossier.id, upload_token, resp_payload)

        return JsonResponse(resp_payload)

    finally:

        _release_upload_token(inflight_key)











@login_required(login_url='login')



@csrf_exempt



@transaction.atomic



def reject_red_form_j_action(request, pk):



    """



    Action for Housing Chief / Superadmin to formally reject a disqualified dossier



    due to a Red Form J code (past housing subsidy or property ownership).



    Sets status to REJECTED_RED, locks the dossier (archived), and logs the official letter.



    """



    dossier = _get_dossier_by_pk(pk)



    profile = getattr(request.user, 'profile', None)



    is_chief = bool(profile and profile.is_housing_chief)



    if not (request.user.is_superuser or is_chief or request.user.is_staff):



        return JsonResponse({



            "status": "error",



            "message": "تنها رئیس مسکن و مدیران سیستم مجاز به صدور ابلاغیه رد صلاحیت و بایگانی قطعی پرونده‌های دارای فرم «ج» قرمز می‌باشند."



        }, status=403)







    try:



        data = json.loads(request.body.decode('utf-8'))



    except Exception:



        data = request.POST







    letter_num = str(data.get("letter_number") or f"1403/رد/{dossier.archive_number or dossier.id}").strip()



    letter_date = str(data.get("letter_date") or "").strip()



    if not letter_date:



        import jdatetime



        letter_date = jdatetime.datetime.now().strftime("%Y/%m/%d")







    reason = str(data.get("reason") or dossier.applicant_form_j_red_description or dossier.spouse_form_j_red_description or "دارای سابقه مسکن دولتی و فاقد شرایط دریافت واحد").strip()







    actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



    actor_role = profile.role_title if profile and profile.role_title else "رئیس مسکن و شهرسازی"







    # Update dossier state



    old_status = dossier.status



    dossier.status = "REJECTED_RED"



    dossier.is_locked = True



    dossier.rejection_letter_number = letter_num



    dossier.rejection_letter_date = letter_date



    dossier.rejection_reason = reason



    dossier.rejected_by = actor_name



    dossier.save()







    # Log electronic audit trail



    import hashlib



    raw_hash = f"{dossier.archive_number or dossier.id}-REJECT_RED-{letter_num}-{letter_date}-{timezone.now().isoformat()}"



    sig_hash = hashlib.sha256(raw_hash.encode('utf-8')).hexdigest()







    WorkflowSignatureLog.objects.create(



        dossier=dossier,



        from_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",



        to_stage="بایگانی پرونده‌های رد صلاحیت شده (کد قرمز فرم ج)",



        actor=actor_name,



        role=actor_role,



        action="REJECT_RED",



        action_label="رد صلاحیت قطعی و صدور نامه عدم احراز شرایط (فرم ج قرمز)",



        notes=f"شماره ابلاغیه: {letter_num} | تاریخ: {letter_date} | علت: {reason}",



        signature_hash=sig_hash



    )







    DossierFieldChangeLog.objects.create(



        dossier=dossier,



        field_name="status",



        field_label="وضعیت فرآیند",



        old_value=old_status,



        new_value="رد صلاحیت - کد قرمز فرم «ج» (عدم واگذاری واحد)",



        changed_by=actor_name,



        role=actor_role,



        stage=dossier.current_stage,



        ip_address=request.META.get('REMOTE_ADDR'),



        timestamp=timezone.now()



    )







    return JsonResponse({



        "status": "success",



        "message": f"نامه رد صلاحیت به شماره {letter_num} صادر و پرونده با وضعیت فاقد شرایط مسکن بایگانی گردید.",



        "dossier_status": dossier.status,



        "is_locked": dossier.is_locked,



        "is_rejected": True,



        "rejection_letter_number": dossier.rejection_letter_number,



        "rejection_letter_date": dossier.rejection_letter_date,



        "rejection_reason": dossier.rejection_reason,



        "rejected_by": dossier.rejected_by,



    })











@csrf_exempt



@transaction.atomic



def return_red_form_j_action(request, pk):



    """



    Action for Housing Chief / Superadmin to return a Red Form J dossier for correction or re-inquiry.



    Unlocks the dossier if it was locked/archived, resets status to RETURNED,



    sets current_stage to target stage (0 or 1), records the official notes,



    optionally resets Form J status to 'در حال استعلام' for fresh verification,



    and logs the event in WorkflowSignatureLog and DossierFieldChangeLog.



    """



    if request.method != "POST":



        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")







    dossier = _get_dossier_by_pk(pk)



    profile = getattr(request.user, 'profile', None)



    is_chief = bool(profile and profile.is_housing_chief)



    if not (request.user.is_superuser or is_chief or request.user.is_staff):



        return JsonResponse({



            "status": "error",



            "message": "تنها رئیس مسکن و مدیران سیستم مجاز به بازگشت پرونده‌های دارای فرم «ج» قرمز جهت اصلاح و استعلام مجدد می‌باشند."



        }, status=403)







    try:



        data = json.loads(request.body.decode('utf-8'))



    except Exception:



        data = request.POST







    try:



        target_stage = int(data.get("target_stage", 0))



    except (ValueError, TypeError):



        target_stage = 0



    target_stage = 1







    notes = str(data.get("notes") or "").strip()



    if len(notes) < 5:



        return JsonResponse({



            "status": "error",



            "message": "ثبت توضیحات و دستور اداری بازگشت جهت اصلاح الزامی است (حداقل ۵ کاراکتر)."



        }, status=400)







    reset_form_j = bool(data.get("reset_form_j", True))







    actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



    actor_role = profile.role_title if profile and profile.role_title else "رئیس مسکن و شهرسازی"







    old_status = dossier.status



    old_stage = dossier.current_stage







    # Unlock and update status



    dossier.is_locked = False



    dossier.status = "RETURNED"



    dossier.current_stage = target_stage



    dossier.return_reason = notes



    dossier.return_by = actor_name



    dossier.return_from_stage = old_stage







    # If requested, reset the red Form J status so applicant/brokerage can re-inquire cleanly



    if reset_form_j:



        if "قرمز" in (dossier.applicant_form_j_status or ""):



            dossier.applicant_form_j_status = "در حال استعلام"



        if "قرمز" in (dossier.spouse_form_j_status or ""):



            dossier.spouse_form_j_status = "در حال استعلام"



        dossier.applicant_form_j_red_description = ""



        dossier.spouse_form_j_red_description = ""







    dossier.save()







    # Generate audit hash



    import hashlib



    raw_hash = f"{dossier.archive_number or dossier.id}-RETURN_RED-{old_stage}-{target_stage}-{timezone.now().isoformat()}"



    sig_hash = "SHA256: " + hashlib.sha256(raw_hash.encode('utf-8')).hexdigest()[:24]







    # Log in WorkflowSignatureLog



    target_title = dossier.STAGE_ROLES.get(target_stage, ('','',f'مرحله {target_stage}'))[2]



    WorkflowSignatureLog.objects.create(



        dossier=dossier,



        from_stage=f"مرحله {old_stage}: {dossier.current_stage_title} (کد قرمز فرم «ج»)",



        to_stage=f"مرحله {target_stage}: {target_title}",



        actor=actor_name,



        role=actor_role,



        action="RETURN",



        action_label="بازگشت جهت اصلاح، رفع مغایرت و استعلام مجدد فرم «ج»",



        notes=notes,



        signature_hash=sig_hash



    )







    # Log in DossierFieldChangeLog



    DossierFieldChangeLog.objects.create(



        dossier=dossier,



        field_name="status",



        field_label="وضعیت فرآیند",



        old_value=old_status,



        new_value="برگشت‌خورده جهت اصلاح و استعلام مجدد",



        changed_by=actor_name,



        role=actor_role,



        stage=target_stage,



        ip_address=request.META.get('REMOTE_ADDR'),



        timestamp=timezone.now()



    )







    return JsonResponse({



        "status": "success",



        "message": f"پرونده با موفقیت جهت اصلاح و استعلام مجدد به مرحله {target_stage} بازگردانده شد و قفل آن باز گردید.",



        "new_stage": target_stage,



        "dossier_status": "RETURNED",



        "is_locked": False,



        "is_rejected": False,



        "applicant_form_j_status": dossier.applicant_form_j_status,



        "spouse_form_j_status": dossier.spouse_form_j_status,



        "hash": sig_hash



    })











@csrf_exempt

@transaction.atomic

def archive_delete_dossier_action(request, pk):

    """

    Action for Admin / Housing Chief to delete and archive a dossier.

    Sets status to DELETED, locks the dossier (archived), records the reason and who deleted it,

    and removes it from active pipeline counts.

    """

    if request.method != "POST":

        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")



    dossier = _get_dossier_by_pk(pk)

    profile = getattr(request.user, 'profile', None)

    is_chief = bool(profile and profile.is_housing_chief)



    if not (request.user.is_superuser or is_chief or request.user.is_staff):

        return JsonResponse({

            "status": "error",

            "message": "تنها مدیران سیستم و رئیس مسکن مجاز به حذف و انتقال پرونده به بایگانی راکد می‌باشند."

        }, status=403)



    try:

        data = json.loads(request.body.decode('utf-8'))

    except Exception:

        data = request.POST



    reason = str(data.get("reason") or "حذف پرونده و بایگانی راکد به دستور مدیر سامانه").strip()

    actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)

    actor_role = profile.role_title if profile and profile.role_title else "مدیر سامانه"



    old_status = dossier.status

    dossier.status = "DELETED"

    dossier.is_locked = True

    dossier.deletion_reason = reason

    dossier.deleted_by = actor_name

    dossier.deleted_at = timezone.now()

    dossier.save()



    import hashlib

    raw_hash = f"{dossier.archive_number or dossier.id}-DELETE-{timezone.now().isoformat()}"

    sig_hash = hashlib.sha256(raw_hash.encode('utf-8')).hexdigest()



    WorkflowSignatureLog.objects.create(

        dossier=dossier,

        from_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

        to_stage="بایگانی راکد پرونده‌های حذفی",

        actor=actor_name,

        role=actor_role,

        action="DELETE",

        action_label="حذف پرونده و انتقال به بایگانی راکد",

        notes=f"علت حذف: {reason}",

        signature_hash=sig_hash

    )



    DossierFieldChangeLog.objects.create(

        dossier=dossier,

        field_name="status",

        field_label="وضعیت فرآیند",

        old_value=old_status,

        new_value="حذف و بایگانی",

        changed_by=actor_name,

        role=actor_role,

        stage=dossier.current_stage,

        ip_address=request.META.get('REMOTE_ADDR'),

        timestamp=timezone.now()

    )



    return JsonResponse({

        "status": "success",

        "message": f"پرونده #{dossier.archive_number or dossier.id} با موفقیت حذف و به بایگانی راکد منتقل گردید (از آمار فعال کسر شد).",

        "dossier_status": dossier.status,

        "is_locked": dossier.is_locked,

        "is_deleted": True,

        "deletion_reason": dossier.deletion_reason,

        "deleted_by": dossier.deleted_by

    })





@csrf_exempt

@transaction.atomic

def restore_deleted_dossier_action(request, pk):

    """

    Action for Admin / Housing Chief to restore an archived/deleted dossier back to the active workflow.

    """

    if request.method != "POST":

        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")



    dossier = _get_dossier_by_pk(pk)

    profile = getattr(request.user, 'profile', None)

    is_chief = bool(profile and profile.is_housing_chief)



    if not (request.user.is_superuser or is_chief or request.user.is_staff):

        return JsonResponse({

            "status": "error",

            "message": "تنها مدیران سیستم مجاز به بازیابی پرونده‌های حذف شده می‌باشند."

        }, status=403)



    actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)

    actor_role = profile.role_title if profile and profile.role_title else "مدیر سامانه"



    old_status = dossier.status

    dossier.status = "IN_PROGRESS"

    dossier.is_locked = False

    dossier.deletion_reason = ""

    dossier.deleted_by = ""

    dossier.deleted_at = None

    dossier.save()



    WorkflowSignatureLog.objects.create(

        dossier=dossier,

        from_stage="بایگانی راکد پرونده‌های حذفی",

        to_stage=f"مرحله {dossier.current_stage}: {dossier.current_stage_title}",

        actor=actor_name,

        role=actor_role,

        action="RESTORE",

        action_label="بازیابی پرونده از بایگانی راکد به چرخه فعال",

        notes="بازیابی و فعال‌سازی مجدد پرونده در گردش کار توسط مدیر سامانه"

    )



    DossierFieldChangeLog.objects.create(

        dossier=dossier,

        field_name="status",

        field_label="وضعیت فرآیند",

        old_value=old_status,

        new_value="در جریان اقدام",

        changed_by=actor_name,

        role=actor_role,

        stage=dossier.current_stage,

        ip_address=request.META.get('REMOTE_ADDR'),

        timestamp=timezone.now()

    )



    return JsonResponse({

        "status": "success",

        "message": f"پرونده #{dossier.archive_number or dossier.id} با موفقیت بازیابی شد و به چرخه فعال مرحله {dossier.current_stage} بازگشت.",

        "dossier_status": dossier.status,

        "is_locked": dossier.is_locked,

        "is_deleted": False

    })





@login_required(login_url='login')



def red_rejection_letter_print_view(request, pk):



    """



    Print-ready view for Red Form J Rejection & Disqualification Letter.



    """



    dossier = _get_dossier_by_pk(pk)



    import jdatetime



    today_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d")



    return render(request, "dossiers/print_red_rejection.html", {



        "dossier": dossier,



        "today_jalali": today_jalali



    })











@csrf_exempt



def upload_scan_attachment_view(request, pk):



    """



    Handles uploading or scanning a new document attachment for the dossier.



    Saves document physically into the root 'uploads/<national_id>/' folder.



    Validates stage-ownership, allowed stages, and generates SHA-256 integrity hash.



    """



    if request.method != "POST":



        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")







    dossier = _get_dossier_by_pk(pk)







    # 1. Dossier lock verification



    if dossier.is_locked:



        return JsonResponse({"status": "error", "message": "این پرونده نهایی و بایگانی شده است و امکان بارگذاری مدارک جدید وجود ندارد."}, status=400)







    # 2. User authorization & role check



    custom_title = request.POST.get("title", "").strip()



    doc_type = request.POST.get("doc_type", "OTHER")







    if not request.user.is_authenticated:

        return JsonResponse({"status": "error", "message": "عدم دسترسی اقدام: لطفاً ابتدا وارد سامانه شوید."}, status=403)



    profile = getattr(request.user, 'profile', None) if request.user.is_authenticated else None



    is_s1718_check_access = (

        not dossier.is_locked

        and dossier.status not in ("REJECTED_RED", "DELETED")

        and can_user_manage_stage17_18_tracking(request.user)

        and doc_type in ("LOAN_CHECK", "PREP_CHECK", "CHECK_RECEIPT", "COMMITMENT_LETTER", "PROMISSORY_NOTE")

    )

    user_can_action = (

        request.user.is_superuser

        or (profile and profile.is_housing_chief)

        or (profile and profile.can_action_stage(dossier.current_stage))

        or is_s1718_check_access

    )

    if not user_can_action:

        return JsonResponse({"status": "error", "message": "عدم دسترسی: شما در مرحله فعلی این پرونده مجاز به بارگذاری مدارک نیستید."}, status=403)







    # Dynamic Actor Attribution



    uploader_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



    uploader_role = profile.role_title if profile and profile.role_title else dossier.current_role







    # Target folder: uploads/<national_id>/



    nat_id = str(dossier.national_id).strip() or "general"



    nat_id_dir = os.path.join(settings.MEDIA_ROOT, nat_id)



    os.makedirs(nat_id_dir, exist_ok=True)







    # Collect files or preview URLs (supports single or batch multi-scan upload)



    uploaded_files = request.FILES.getlist("files") or request.FILES.getlist("file")



    preview_urls = request.POST.getlist("preview_urls") or ([request.POST.get("preview_url")] if request.POST.get("preview_url") else [])



    preview_urls = [u for u in preview_urls if u and str(u).strip()]







    upload_token = (request.POST.get("upload_token") or "").strip()[:64]

    cached_resp, inflight_key = _begin_upload_token(dossier.id, upload_token)

    if cached_resp is not None:

        return cached_resp

    try:

        created_attachments = []



        timestamp_prefix = timezone.now().strftime('%Y%m%d_%H%M%S')







        if uploaded_files:



            total_files = len(uploaded_files)



            for idx, up_file in enumerate(uploaded_files, start=1):



                orig_name = up_file.name



                name_base, ext = os.path.splitext(orig_name)



                clean_ext = (ext or ".jpg").lower()



                if doc_type == "TITLE_DEED":

                    standard_name = f"{nat_id}_arse{clean_ext}" if total_files == 1 else f"{nat_id}_arse_{idx}{clean_ext}"

                    default_title = f"اسکن سند عرصه - {nat_id}" if total_files == 1 else f"اسکن سند عرصه ({nat_id}) - برگه {idx}"

                elif doc_type == "AFFIDAVIT":

                    standard_name = f"{nat_id}_affidavit{clean_ext}" if total_files == 1 else f"{nat_id}_affidavit_{idx}{clean_ext}"

                    default_title = f"اسکن اقرارنامه - {nat_id}" if total_files == 1 else f"اسکن اقرارنامه ({nat_id}) - برگه {idx}"

                elif doc_type == "INFO_FORM":

                    standard_name = f"{nat_id}_info_form{clean_ext}" if total_files == 1 else f"{nat_id}_info_form_{idx}{clean_ext}"

                    default_title = f"اسکن فرم اطلاعات - {nat_id}" if total_files == 1 else f"اسکن فرم اطلاعات ({nat_id}) - برگه {idx}"

                elif doc_type == "PREP_CHECK":

                    standard_name = f"{nat_id}_prep_check_{idx}{clean_ext}"

                    default_title = f"چک آماده‌سازی ({nat_id}) - برگه {idx}"

                elif doc_type == "LOAN_CHECK":

                    standard_name = f"{nat_id}_loan_check_{idx}{clean_ext}"

                    default_title = f"چک تسهیلات دهک ({nat_id}) - برگه {idx}"

                elif doc_type == "LEASE_CONTRACT":

                    standard_name = f"{nat_id}_lease_contract{clean_ext}" if total_files == 1 else f"{nat_id}_lease_contract_{idx}{clean_ext}"

                    default_title = f"اسکن سند قرارداد اجاره - {nat_id}" if total_files == 1 else f"اسکن سند قرارداد اجاره ({nat_id}) - برگه {idx}"

                else:

                    standard_name = orig_name

                    default_title = name_base or f"برگه اسکن {idx}"



                safe_name = f"{timestamp_prefix}_{standard_name}" if os.path.exists(os.path.join(nat_id_dir, standard_name)) else standard_name



                file_path = os.path.join(nat_id_dir, safe_name)







                hasher = hashlib.sha256()



                with open(file_path, "wb") as f:



                    for chunk in up_file.chunks():



                        hasher.update(chunk)



                        f.write(chunk)



                file_hash = "SHA256: " + hasher.hexdigest()[:24]



                saved_url = f"/uploads/{nat_id}/{safe_name}"







                if custom_title:



                    item_title = f"{custom_title} (برگه {idx})" if total_files > 1 else custom_title



                else:



                    item_title = default_title







                att = DossierAttachment.objects.create(



                    dossier=dossier,



                    stage=dossier.current_stage,



                    doc_type=doc_type,



                    title=item_title,



                    file_name=safe_name,



                    file_sha256=file_hash,



                    uploaded_by=uploader_name,

                    uploaded_by_user=request.user if request.user.is_authenticated else None,

                    preview_url=saved_url



                )



                created_attachments.append(att)







        elif preview_urls:



            total_previews = len(preview_urls)



            for idx, p_url in enumerate(preview_urls, start=1):



                clean_ext = ".jpg"

                if doc_type == "TITLE_DEED":

                    standard_name = f"{nat_id}_arse{clean_ext}" if total_previews == 1 else f"{nat_id}_arse_{idx}{clean_ext}"

                    default_title = f"اسکن سند عرصه - {nat_id}" if total_previews == 1 else f"اسکن سند عرصه ({nat_id}) - برگه {idx}"

                elif doc_type == "AFFIDAVIT":

                    standard_name = f"{nat_id}_affidavit{clean_ext}" if total_previews == 1 else f"{nat_id}_affidavit_{idx}{clean_ext}"

                    default_title = f"اسکن اقرارنامه - {nat_id}" if total_previews == 1 else f"اسکن اقرارنامه ({nat_id}) - برگه {idx}"

                elif doc_type == "INFO_FORM":

                    standard_name = f"{nat_id}_info_form{clean_ext}" if total_previews == 1 else f"{nat_id}_info_form_{idx}{clean_ext}"

                    default_title = f"اسکن فرم اطلاعات - {nat_id}" if total_previews == 1 else f"اسکن فرم اطلاعات ({nat_id}) - برگه {idx}"

                elif doc_type == "PREP_CHECK":

                    standard_name = f"{nat_id}_prep_check_{idx}{clean_ext}"

                    default_title = f"چک آماده‌سازی ({nat_id}) - برگه {idx}"

                elif doc_type == "LOAN_CHECK":

                    standard_name = f"{nat_id}_loan_check_{idx}{clean_ext}"

                    default_title = f"چک تسهیلات دهک ({nat_id}) - برگه {idx}"

                elif doc_type == "LEASE_CONTRACT":

                    standard_name = f"{nat_id}_lease_contract{clean_ext}" if total_previews == 1 else f"{nat_id}_lease_contract_{idx}{clean_ext}"

                    default_title = f"اسکن سند قرارداد اجاره - {nat_id}" if total_previews == 1 else f"اسکن سند قرارداد اجاره ({nat_id}) - برگه {idx}"

                else:

                    standard_name = f"scan_{timestamp_prefix}_{idx}.jpg"

                    default_title = f"اسکن مدرک پرونده (برگه {idx})"



                file_name = f"{timestamp_prefix}_{standard_name}" if os.path.exists(os.path.join(nat_id_dir, standard_name)) else standard_name



                file_path = os.path.join(nat_id_dir, file_name)



                saved_url = f"/uploads/{nat_id}/{file_name}"







                if p_url.startswith("data:"):



                    try:



                        import base64



                        _, encoded = p_url.split(",", 1)



                        file_bytes = base64.b64decode(encoded)



                        with open(file_path, "wb") as f:



                            f.write(file_bytes)



                        file_hash = "SHA256: " + hashlib.sha256(file_bytes).hexdigest()[:24]



                    except Exception:



                        file_hash = "SHA256: " + hashlib.sha256(f"{file_name}-{timezone.now().isoformat()}".encode()).hexdigest()[:24]



                else:



                    file_hash = "SHA256: " + hashlib.sha256(f"{file_name}-{timezone.now().isoformat()}".encode()).hexdigest()[:24]







                if custom_title:



                    item_title = f"{custom_title} (برگه {idx})" if total_previews > 1 else custom_title



                else:



                    item_title = default_title







                att = DossierAttachment.objects.create(



                    dossier=dossier,



                    stage=dossier.current_stage,



                    doc_type=doc_type,



                    title=item_title,



                    file_name=file_name,



                    file_sha256=file_hash,



                    uploaded_by=uploader_name,

                    uploaded_by_user=request.user if request.user.is_authenticated else None,

                    preview_url=saved_url



                )



                created_attachments.append(att)



        else:



            return JsonResponse({"status": "error", "message": "هیچ فایل یا برگه اسکنی جهت بارگذاری ارسال نشده است."}, status=400)







        # Consolidated audit log



        if len(created_attachments) == 1:



            single_att = created_attachments[0]



            action_label = f"بارگذاری سند: {single_att.title}"



            notes_str = f"سند «{single_att.title}» با موفقیت اسکن و در پوشه اختصاصی کد ملی {nat_id} ذخیره گردید."



            log_hash = single_att.file_sha256



        else:



            action_label = f"بارگذاری دسته‌جمعی {len(created_attachments)} برگ سند"



            notes_str = f"تعداد {len(created_attachments)} برگ سند اسکن‌شده با موفقیت در پوشه اختصاصی کد ملی {nat_id} ثبت و بایگانی گردید."



            log_hash = created_attachments[0].file_sha256







        WorkflowSignatureLog.objects.create(



            dossier=dossier,



            from_stage=f"مرحله {dossier.current_stage}",



            to_stage=f"مرحله {dossier.current_stage}",



            actor=uploader_name,



            role=uploader_role,



            action="SUBMIT",



            action_label=action_label,



            signature_hash=log_hash,



            notes=notes_str



        )







        client_ip = request.META.get('REMOTE_ADDR')



        for att_item in created_attachments:



            DossierFieldChangeLog.objects.create(



                dossier=dossier,



                field_name="attachment",



                field_label="بارگذاری و الصاق سند",



                old_value="-",



                new_value=f"{att_item.title} ({att_item.file_name})",



                changed_by=uploader_name,



                role=uploader_role,



                stage=dossier.current_stage,



                ip_address=client_ip



            )







        now_jalali = to_jalali_str(timezone.now(), "%Y/%m/%d %H:%M")

        att_payloads = [

            _serialize_dossier_attachment(a, user=request.user, dossier=dossier, upload_date=now_jalali)

            for a in created_attachments

        ]







        resp_payload = {



            "status": "success",



            "count": len(created_attachments),



            "message": f"{len(created_attachments)} برگ سند با موفقیت بارگذاری و الصاق شد.",



            "attachments": att_payloads,



            "attachment": att_payloads[0] if att_payloads else None



        }

        _finish_upload_token(dossier.id, upload_token, resp_payload)

        return JsonResponse(resp_payload)

    finally:

        _release_upload_token(inflight_key)











@csrf_exempt



def delete_scan_attachment_view(request, pk, attachment_id):



    """



    Deletes an attachment from the dossier and physically removes the file from disk if present.



    Authorized for housing chief, admin, uploader, or experts assigned to this stage.



    """



    if request.method != "POST":



        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")







    dossier = _get_dossier_by_pk(pk)



    if dossier.is_locked:



        return JsonResponse({"status": "error", "message": "این پرونده نهایی و بایگانی شده است و امکان حذف اسناد وجود ندارد."}, status=400)







    attachment = get_object_or_404(DossierAttachment, id=attachment_id, dossier=dossier)



    doc_type = attachment.doc_type







    if not request.user.is_authenticated:

        return JsonResponse({"status": "error", "message": "شما مجوز حذف مدارک در این پرونده را ندارید."}, status=403)



    profile = getattr(request.user, 'profile', None) if request.user.is_authenticated else None



    is_s1718_check_access = (

        not dossier.is_locked

        and dossier.status not in ("REJECTED_RED", "DELETED")

        and can_user_manage_stage17_18_tracking(request.user)

        and attachment.doc_type in ("LOAN_CHECK", "PREP_CHECK", "CHECK_RECEIPT")

    )

    user_can_action = (

        request.user.is_superuser

        or (profile and profile.is_housing_chief)

        or (profile and profile.can_action_stage(dossier.current_stage))

        or is_s1718_check_access

    )

    if not user_can_action:

        return JsonResponse({"status": "error", "message": "عدم دسترسی: شما در مرحله فعلی این پرونده مجاز به حذف مدارک نیستید."}, status=403)



    if not _is_attachment_uploader(request.user, attachment):

        return JsonResponse(

            {"status": "error", "message": "امکان حذف وجود ندارد: فقط کاربری که این تصویر را بارگذاری کرده است مجاز به حذف آن می‌باشد."},

            status=403,

        )







    # Physical file cleanup if inside MEDIA_ROOT



    if attachment.preview_url and attachment.preview_url.startswith("/uploads/"):



        rel_path = attachment.preview_url[len("/uploads/"):].lstrip("/")



        file_disk_path = os.path.join(settings.MEDIA_ROOT, rel_path)



        if os.path.exists(file_disk_path) and os.path.isfile(file_disk_path):



            try:



                os.remove(file_disk_path)



            except Exception:



                pass







    att_title = attachment.title



    att_id = attachment.id



    attachment.delete()







    actor_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username if request.user.is_authenticated else "کاربر سامانه")



    actor_role = profile.role_title if profile and profile.role_title else dossier.current_role







    WorkflowSignatureLog.objects.create(



        dossier=dossier,



        from_stage=f"مرحله {dossier.current_stage}",



        to_stage=f"مرحله {dossier.current_stage}",



        actor=actor_name,



        role=actor_role,



        action="DELETE",



        action_label=f"حذف مدرک: {att_title}",



        notes=f"مدرک پیوست «{att_title}» (شناسه {att_id}) از پرونده حذف گردید."



    )







    client_ip = request.META.get('REMOTE_ADDR')



    DossierFieldChangeLog.objects.create(



        dossier=dossier,



        field_name="attachment",



        field_label="حذف مدرک پیوست",



        old_value=f"{att_title} ({attachment.file_name})",



        new_value="حذف قطعی از پرونده",



        changed_by=actor_name,



        role=actor_role,



        stage=dossier.current_stage,



        ip_address=client_ip



    )







    return JsonResponse({"status": "success", "message": f"مدرک «{att_title}» با موفقیت حذف گردید.", "attachment_id": att_id})











# --------------------------------------------------------------------------------------------------



# Enterprise Authentication & Profile Views



# --------------------------------------------------------------------------------------------------







@never_cache



@ensure_csrf_cookie



def user_login_view(request):



    """



    Renders login view with branded UI and authenticates staff/experts.



    """



    if request.user.is_authenticated:



        return redirect("dossier_list")







    error = None



    next_url = request.GET.get("next") or request.POST.get("next") or ""







    if request.method == "POST":



        username = request.POST.get("username", "").strip()



        password = request.POST.get("password", "").strip()







        user = authenticate(request, username=username, password=password)



        if user is not None:



            if user.is_active:



                login(request, user)



                profile = getattr(user, 'profile', None)



                if profile and profile.must_change_password:



                    return redirect("first_login_setup")



                display_name = profile.full_name if profile and profile.full_name else user.username



                messages.info(request, display_name, extra_tags="login_dialog")



                if next_url and next_url.startswith("/"):



                    return redirect(next_url)



                return redirect("dossier_list")



            else:



                error = "حساب کاربری شما غیرفعال شده است. لطفاً با مدیر سیستم تماس بگیرید."



        else:



            error = "نام کاربری یا کلمه عبور وارد شده نامعتبر است."







    return render(request, "auth/login.html", {"error": error, "next": next_url})











@never_cache



def user_logout_view(request):



    """



    Terminates authenticated session and safely redirects to login page.



    """



    logout(request)



    messages.info(request, "شما با موفقیت از سامانه خارج شدید.")



    return redirect("login")











@login_required(login_url='login')



def user_profile_view(request):



    """



    Displays current user information, organizational credentials, and password management.



    """



    if request.method == "POST":



        action = request.POST.get("action")



        if action == "change_password":



            old_password = request.POST.get("old_password", "")



            new_password = request.POST.get("new_password", "")



            confirm_password = request.POST.get("confirm_password", "")







            if not request.user.check_password(old_password):



                messages.error(request, "کلمه عبور فعلی نادرست وارد شده است.")



            elif new_password != confirm_password:



                messages.error(request, "تکرار کلمه عبور جدید مطابقت ندارد.")



            elif len(new_password) < 6:



                messages.error(request, "کلمه عبور جدید باید حداقل ۶ کاراکتر باشد.")



            else:



                request.user.set_password(new_password)



                request.user.save()



                update_session_auth_hash(request, request.user)



                messages.success(request, "کلمه عبور حساب کاربری شما با موفقیت بروزرسانی گردید.")



                return redirect("user_profile")



        elif action == "update_avatar":



            avatar_file = request.FILES.get("avatar")



            cropped_avatar = request.POST.get("cropped_avatar_data")



            profile = getattr(request.user, 'profile', None)



            payload = cropped_avatar or avatar_file



            if profile and payload:



                success = _process_and_save_avatar(profile, payload)



                if success:



                    messages.success(request, "تصویر پروفایل شما با موفقیت بروزرسانی شد.")



                else:



                    messages.error(request, "خطا در پردازش و ذخیره تصویر پروفایل.")



            else:



                messages.error(request, "لطفاً ابتدا یک تصویر برای پروفایل انتخاب فرمایید.")



            return redirect("user_profile")



        elif action == "update_signature":



            sig_file = request.FILES.get("signature_image")



            cropped_sig = request.POST.get("cropped_signature_data")



            canvas_sig = request.POST.get("canvas_signature_data")



            profile = getattr(request.user, 'profile', None)



            payload = cropped_sig or canvas_sig or sig_file



            if profile and payload:



                success = _process_and_save_signature(profile, payload)



                if success:



                    messages.success(request, "تصویر امضای الکترونیکی شما با موفقیت برش خورده و ثبت گردید.")



                else:



                    messages.error(request, "خطا در پردازش و ذخیره‌سازی تصویر امضا.")



            else:



                messages.error(request, "لطفاً تصویر نمونه امضا را برش داده یا فایل آن را انتخاب فرمایید.")



            return redirect("user_profile")







    date_joined_jalali = "-"

    if request.user.date_joined:

        try:

            import jdatetime

            date_joined_jalali = jdatetime.datetime.fromgregorian(datetime=request.user.date_joined).strftime("%Y/%m/%d")

        except Exception:

            date_joined_jalali = "-"



    return render(

        request,

        "auth/profile.html",

        {

            "user": request.user,

            "date_joined_jalali": date_joined_jalali,

        },

    )













@login_required

@require_POST
def set_ui_mode(request):
    if not request.user.is_authenticated:
        return JsonResponse({"status": "error", "message": "احراز هویت الزامی است."}, status=401)

    profile = getattr(request.user, "profile", None)
    can_change = request.user.is_superuser or request.user.is_staff or (profile and (profile.is_housing_chief or profile.can_change_ui_mode))
    if not can_change:
        return JsonResponse({
            "status": "error",
            "message": "شما مجوز تغییر حالت نمایش را ندارید و موظف به استفاده از حالت تعیین‌شده در مدیریت کاربران هستید."
        }, status=403)

    try:
        data = json.loads(request.body or "{}")
    except ValueError:
        data = {}
    mode = data.get("mode")
    if mode not in ("simple", "advanced"):
        return JsonResponse({"status": "error", "message": "حالت نامعتبر است."}, status=400)

    if profile is None:
        profile, _ = UserProfile.objects.get_or_create(
            user=request.user,
            defaults={"full_name": request.user.get_full_name() or request.user.username},
        )
    profile.ui_mode = mode
    profile.save(update_fields=["ui_mode"])
    return JsonResponse({"status": "success", "mode": mode})





def _process_and_save_avatar(profile, file_or_b64):



    """



    Standardizes user avatar to square 1:1 JPEG (320x320) with center crop.



    """



    if not file_or_b64:



        return False



    try:



        from PIL import Image



        from io import BytesIO



        import base64



        from django.core.files.base import ContentFile



        from django.utils import timezone







        img = None



        if isinstance(file_or_b64, str):



            if ";base64," in file_or_b64:



                _, imgstr = file_or_b64.split(";base64,", 1)



            else:



                imgstr = file_or_b64



            img = Image.open(BytesIO(base64.b64decode(imgstr)))



        elif hasattr(file_or_b64, "read"):



            img = Image.open(file_or_b64)







        if img:



            if img.mode in ("RGBA", "P"):



                img = img.convert("RGB")



            w, h = img.size



            min_side = min(w, h)



            left = (w - min_side) // 2



            top = (h - min_side) // 2



            cropped = img.crop((left, top, left + min_side, top + min_side)).resize((320, 320), Image.Resampling.LANCZOS)







            buf = BytesIO()



            cropped.save(buf, format="JPEG", quality=90)



            buf.seek(0)



            filename = f"avatar_{profile.user_id}_{int(timezone.now().timestamp())}.jpg"



            profile.avatar.save(filename, ContentFile(buf.getvalue()), save=True)



            return True



    except Exception as e:



        logger.warning(f"Error processing avatar for user {profile.user_id}: {e}")



        if hasattr(file_or_b64, "read"):



            profile.avatar = file_or_b64



            profile.save()



            return True



    return False











def _normalize_signature_image(img):



    """White paper -> transparent, trim margins, cap size. Returns RGBA image or None if blank."""



    from PIL import Image, ImageOps



    img = ImageOps.exif_transpose(img).convert("RGBA")



    alpha = img.getchannel("A")



    if alpha.getextrema()[0] == 255:                      # fully opaque: photo/scan on white



        gray = img.convert("L")



        gray_ac = ImageOps.autocontrast(gray, cutoff=1)



        alpha = gray_ac.point(lambda p: 0 if p >= 215 else min(255, int((215 - p) * 255 / 100)))



        img.putalpha(alpha)



    bbox = alpha.point(lambda a: 255 if a > 30 else 0).getbbox()



    if not bbox:



        return None



    pad = max(4, int(0.02 * max(img.size)))



    l, t, r, b = bbox



    img = img.crop((max(0, l - pad), max(0, t - pad), min(img.width, r + pad), min(img.height, b + pad)))



    img.thumbnail((1200, 600), Image.Resampling.LANCZOS)



    return img















def _process_and_save_signature(profile, file_or_b64):



    """



    Standardizes cropped or drawn signature as high-res PNG with proper bounding.



    """



    if not file_or_b64:



        return False



    try:



        from PIL import Image



        from io import BytesIO



        import base64



        from django.core.files.base import ContentFile



        from django.utils import timezone







        img = None



        if isinstance(file_or_b64, str):



            if ";base64," in file_or_b64:



                _, imgstr = file_or_b64.split(";base64,", 1)



            else:



                imgstr = file_or_b64



            img = Image.open(BytesIO(base64.b64decode(imgstr)))



        elif hasattr(file_or_b64, "read"):



            img = Image.open(file_or_b64)







        if img:



            img = _normalize_signature_image(img)



            if img is None:



                return False







            buf = BytesIO()



            img.save(buf, format="PNG", compress_level=4)



            buf.seek(0)



            filename = f"sig_{profile.user_id}_{int(timezone.now().timestamp())}.png"



            profile.signature_image.save(filename, ContentFile(buf.getvalue()), save=True)



            return True



    except Exception as e:



        logger.warning(f"Error processing signature for user {profile.user_id}: {e}")



        if hasattr(file_or_b64, "read"):



            profile.signature_image = file_or_b64



            profile.save()



            return True



    return False











@login_required(login_url='login')



def first_login_setup_view(request):



    """



    Mandatory security onboarding screen for users on initial login:



    Forces setting a private password, uploading avatar, and capturing & cropping their signature picture.



    """



    profile = getattr(request.user, 'profile', None)



    if not profile or not profile.must_change_password:



        return redirect("dossier_list")







    error = None



    if request.method == "POST":



        new_password = request.POST.get("new_password", "").strip()



        confirm_password = request.POST.get("confirm_password", "").strip()



        sig_file = request.FILES.get("signature_image")



        cropped_sig = request.POST.get("cropped_signature_data", "").strip()



        canvas_sig = request.POST.get("canvas_signature_data", "").strip()



        avatar_file = request.FILES.get("avatar")



        cropped_avatar = request.POST.get("cropped_avatar_data", "").strip()







        sig_payload = cropped_sig or canvas_sig or sig_file







        if len(new_password) < 6:



            error = "کلمه عبور جدید باید حداقل ۶ کاراکتر باشد."



        elif new_password != confirm_password:



            error = "کلمه عبور جدید با تکرار آن یکسان نیست."



        elif not sig_payload:



            error = "عکس‌برداری و برش یا بارگذاری نمونه امضای الکترونیک الزامی است."



        else:



            # Process avatar if provided



            if cropped_avatar or avatar_file:



                _process_and_save_avatar(profile, cropped_avatar or avatar_file)







            # Process signature



            sig_saved = _process_and_save_signature(profile, sig_payload)



            if not sig_saved:



                error = "خطا در پردازش یا ذخیره‌سازی تصویر امضا. لطفاً مجدداً تلاش فرمایید."



            else:



                request.user.set_password(new_password)



                request.user.save()



                profile.must_change_password = False



                profile.save()



                update_session_auth_hash(request, request.user)



                messages.success(request, "کلمه عبور اختصاصی، تصویر پروفایل و نمونه امضای دیجیتال شما با موفقیت ثبت گردید.")



                return redirect("dossier_list")







    return render(request, "auth/first_login_setup.html", {"error": error})











# --------------------------------------------------------------------------------------------------



# Staff & User Management Administration Views



# --------------------------------------------------------------------------------------------------







@login_required(login_url='login')



def users_management_view(request):



    """



    Admin control panel to manage registered experts, review access rights, and assign stages.



    Accessible to Superadmin, Staff, and Housing Chief (رئیس مسکن).



    """



    profile = getattr(request.user, 'profile', None)



    if getattr(profile, 'is_readonly', False) or not (request.user.is_staff or request.user.is_superuser or (profile and profile.is_housing_chief)):



        messages.error(request, "دسترسی به بخش مدیریت کاربران نیازمند مجوز مدیر سیستم یا رئیس مسکن است.")



        return redirect("dossier_list")







    users = User.objects.all().select_related("profile").order_by("id")



    count_brokerage = 0



    count_directorate = 0



    count_system = 0



    count_chief = 0

    count_readonly = 0







    all_stages_meta = [



        {"id": i, "title": role_tuple[2], "role": role_tuple[1], "unit": role_tuple[0]}



        for i, role_tuple in HousingDossier.STAGE_ROLES.items()



    ]







    users_data = []



    for u in users:



        p = getattr(u, 'profile', None)



        org = p.organization if p else "brokerage"



        if org == "brokerage":



            count_brokerage += 1



        elif org == "directorate":



            count_directorate += 1



        else:



            count_system += 1







        is_chief = bool(p and p.is_housing_chief)



        if is_chief:



            count_chief += 1



        is_ro = bool(p and getattr(p, 'is_readonly', False))

        if is_ro:

            count_readonly += 1







        allowed_raw = p.allowed_stages if p else "all"



        if allowed_raw == "all" or is_chief or u.is_superuser:



            parsed_stages = "all"



            stage_pills = [{"id": "all", "title": "کلیه ۲۲ مرحله (اختیارات تام)"}]



        else:



            nums = [int(s.strip()) for s in allowed_raw.split(',') if s.strip().isdigit()]



            stage_pills = [{"id": s, "title": f"مرحله {s}: {HousingDossier.STAGE_ROLES.get(s, ('','',f'مرحله {s}'))[2]}"} for s in nums]



            parsed_stages = ",".join(str(s) for s in nums)







        users_data.append({



            "id": u.pk,



            "username": u.username,



            "full_name": p.full_name if p and p.full_name else u.username,



            "organization": org,



            "role_title": p.role_title if p and p.role_title else "کارشناس اقدام‌کننده",



            "personnel_code": p.personnel_code if p else "",



            "phone_number": p.phone_number if p else "",



            "national_id": p.national_id if p else "",



            "can_sign": p.can_sign if p else True,



            "is_housing_chief": is_chief,

            "is_readonly": is_ro,



            "is_superuser": u.is_superuser,



            "is_active": u.is_active,



            "allowed_stages": allowed_raw,



            "parsed_stages": parsed_stages,

            "stage_pills": stage_pills,

            "ui_mode": getattr(p, "ui_mode", "simple") if p else "simple",

            "can_change_ui_mode": bool(p and p.can_change_ui_mode),

            "allowed_to_change_ui_mode": bool(u.is_superuser or u.is_staff or (p and (p.is_housing_chief or p.can_change_ui_mode))),

        })







    # Calculate stage coverage for control by stage



    stage_experts_count = {i: 0 for i in range(1, 23)}



    for ud in users_data:



        raw = ud.get("allowed_stages", "")



        if raw == "all" or ud.get("is_housing_chief") or ud.get("is_superuser"):



            for i in range(1, 23):



                stage_experts_count[i] += 1



        else:



            nums = [int(s.strip()) for s in raw.split(',') if s.strip().isdigit()]



            for s in nums:



                if 1 <= s <= 22:



                    stage_experts_count[s] += 1







    for stg in all_stages_meta:



        stg["experts_count"] = stage_experts_count.get(stg["id"], 0)







    context = {



        "users": users,



        "users_data": users_data,



        "users_json": json.dumps(users_data, ensure_ascii=False),



        "all_stages_meta": all_stages_meta,



        "count_brokerage": count_brokerage,



        "count_directorate": count_directorate,



        "count_system": count_system,



        "count_chief": count_chief,

        "count_readonly": count_readonly,



    }



    return render(request, "admin/users_manage.html", context)











@login_required(login_url='login')



def edit_user_action(request, user_id):



    """



    Updates profile, organization, roles, housing chief status, and allowed stages for a user.



    Accessible to Superadmin, Staff, and Housing Chief.



    """



    profile = getattr(request.user, 'profile', None)



    if getattr(profile, 'is_readonly', False) or not (request.user.is_staff or request.user.is_superuser or (profile and profile.is_housing_chief)):



        return HttpResponseBadRequest("مجوز غیرمجاز")







    if request.method == "POST":



        target_user = get_object_or_404(User, id=user_id)



        target_profile, _ = UserProfile.objects.get_or_create(user=target_user)







        full_name = request.POST.get("full_name", "").strip()



        role_title = request.POST.get("role_title", "").strip()



        organization = request.POST.get("organization", "brokerage").strip()



        personnel_code = request.POST.get("personnel_code", "").strip()



        phone_number = request.POST.get("phone_number", "").strip()



        national_id = request.POST.get("national_id", "").strip()



        is_housing_chief = bool(request.POST.get("is_housing_chief"))

        is_readonly = bool(request.POST.get("is_readonly"))

        can_sign = bool(request.POST.get("can_sign"))



        is_active = bool(request.POST.get("is_active"))

        ui_mode = request.POST.get("ui_mode", "simple").strip()
        if ui_mode not in ("simple", "advanced"):
            ui_mode = "simple"
        can_change_ui_mode = bool(request.POST.get("can_change_ui_mode"))







        stages_selected = request.POST.getlist("stages_selected")



        stages_text = request.POST.get("allowed_stages", "").strip()







        if is_readonly:

            is_housing_chief = False

            can_sign = False

            allowed_stages = "all"

            target_user.is_staff = False

        elif is_housing_chief:



            allowed_stages = "all"



            target_user.is_staff = True



        elif stages_selected:



            if "all" in stages_selected:



                allowed_stages = "all"



            else:



                try:



                    sorted_stages = sorted([int(s) for s in stages_selected if s.isdigit()])



                    allowed_stages = ",".join(str(s) for s in sorted_stages)



                except Exception:



                    allowed_stages = ",".join(stages_selected)



        elif stages_text:



            allowed_stages = stages_text



        else:



            allowed_stages = ""







        if organization == "system":



            target_user.is_staff = True







        if full_name:



            target_profile.full_name = full_name



        target_profile.role_title = role_title or "کارشناس اقدام‌کننده"



        target_profile.organization = organization



        target_profile.personnel_code = personnel_code



        target_profile.phone_number = phone_number



        target_profile.national_id = national_id



        target_profile.is_housing_chief = is_housing_chief

        target_profile.is_readonly = is_readonly



        target_profile.allowed_stages = allowed_stages



        target_profile.can_sign = can_sign and not is_readonly

        target_profile.ui_mode = ui_mode

        target_profile.can_change_ui_mode = can_change_ui_mode

        target_profile.save()







        # Update user active status (prevent deactivating own account)



        if target_user != request.user:



            target_user.is_active = is_active



        target_user.save()







        messages.success(request, f"دسترسی‌ها، مراحل و مشخصات کاربر «{target_user.username}» با موفقیت بروزرسانی شد.")







    return redirect("users_management")











@login_required(login_url='login')



def create_user_action(request):



    """



    Creates a new expert / staff user account and associated UserProfile with specific stage permissions.



    """



    profile = getattr(request.user, 'profile', None)



    if getattr(profile, 'is_readonly', False) or not (request.user.is_staff or request.user.is_superuser or (profile and profile.is_housing_chief)):



        return HttpResponseBadRequest("مجوز غیرمجاز")







    if request.method == "POST":



        username = request.POST.get("username", "").strip()



        password = request.POST.get("password", "").strip()



        full_name = request.POST.get("full_name", "").strip()



        organization = request.POST.get("organization", "brokerage").strip()



        role_title = request.POST.get("role_title", "").strip()



        personnel_code = request.POST.get("personnel_code", "").strip()



        phone_number = request.POST.get("phone_number", "").strip()



        can_sign = bool(request.POST.get("can_sign"))



        is_housing_chief = bool(request.POST.get("is_housing_chief"))

        is_readonly = bool(request.POST.get("is_readonly"))

        ui_mode = request.POST.get("ui_mode", "simple").strip()
        if ui_mode not in ("simple", "advanced"):
            ui_mode = "simple"
        can_change_ui_mode = bool(request.POST.get("can_change_ui_mode"))



        



        stages_selected = request.POST.getlist("stages_selected")



        stages_text = request.POST.get("allowed_stages", "").strip()







        if is_readonly:

            is_housing_chief = False

            can_sign = False

            allowed_stages = "all"

        elif is_housing_chief:



            allowed_stages = "all"



        elif stages_selected:



            if "all" in stages_selected:



                allowed_stages = "all"



            else:



                try:



                    sorted_stages = sorted([int(s) for s in stages_selected if s.isdigit()])



                    allowed_stages = ",".join(str(s) for s in sorted_stages)



                except Exception:



                    allowed_stages = ",".join(stages_selected)



        elif stages_text:



            allowed_stages = stages_text



        else:



            allowed_stages = ""







        if not username or not password or not full_name:



            messages.error(request, "تکمیل نام کاربری، کلمه عبور و نام کامل الزامی است.")



            return redirect("users_management")







        if User.objects.filter(username=username).exists():



            messages.error(request, f"نام کاربری «{username}» قبلاً در سامانه ثبت شده است.")



            return redirect("users_management")







        is_staff = (organization == "system" or is_housing_chief) and not is_readonly



        new_user = User.objects.create_user(



            username=username,



            password=password,



            is_staff=is_staff



        )



        user_prof, _ = UserProfile.objects.get_or_create(user=new_user)



        user_prof.full_name = full_name



        user_prof.organization = organization



        user_prof.role_title = role_title or "کارشناس"



        user_prof.personnel_code = personnel_code



        user_prof.phone_number = phone_number



        user_prof.can_sign = can_sign and not is_readonly



        user_prof.is_housing_chief = is_housing_chief

        user_prof.is_readonly = is_readonly



        user_prof.allowed_stages = allowed_stages if not (is_housing_chief or is_readonly) else "all"



        user_prof.is_active_expert = True

        if is_readonly:

            user_prof.must_change_password = False

        user_prof.ui_mode = ui_mode

        user_prof.can_change_ui_mode = can_change_ui_mode

        user_prof.save()



        messages.success(request, f"کارشناس جدید «{full_name}» با نام کاربری «{username}» با موفقیت افزوده شد.")







    return redirect("users_management")











@login_required(login_url='login')



def toggle_user_status_action(request, user_id):



    """



    Toggles is_active flag for the specified user account.



    """



    profile = getattr(request.user, 'profile', None)



    if not (request.user.is_staff or request.user.is_superuser or (profile and profile.is_housing_chief)):



        return HttpResponseBadRequest("مجوز غیرمجاز")







    target_user = get_object_or_404(User, id=user_id)



    if target_user == request.user:



        messages.warning(request, "امکان غیرفعال‌سازی حساب کاربری جاری خودتان وجود ندارد.")



    else:



        target_user.is_active = not target_user.is_active



        target_user.save()



        st_text = "فعال" if target_user.is_active else "غیرفعال"



        messages.success(request, f"وضعیت حساب کاربر «{target_user.username}» به «{st_text}» تغییر یافت.")







    return redirect("users_management")











@login_required(login_url='login')



def reset_user_password_action(request, user_id):



    """



    Resets the password for a selected user account.



    """



    profile = getattr(request.user, 'profile', None)



    if not (request.user.is_staff or request.user.is_superuser or (profile and profile.is_housing_chief)):



        return HttpResponseBadRequest("مجوز غیرمجاز")







    target_user = get_object_or_404(User, id=user_id)



    new_pw = request.POST.get("new_password", "").strip()



    if len(new_pw) < 6:



        messages.error(request, "کلمه عبور جدید باید حداقل ۶ کاراکتر باشد.")



    else:



        target_user.set_password(new_pw)



        target_user.save()



        messages.success(request, f"کلمه عبور کاربر «{target_user.username}» با موفقیت بازنشانی شد.")







    return redirect("users_management")











@login_required(login_url='login')



def audit_logs_view(request):



    """



    Comprehensive System Audit Deck for Super Admin and Housing Chief (رئیس مسکن).



    Displays exhaustive historical logging of all field alterations and electronic signatures across all dossiers.



    """



    profile = getattr(request.user, 'profile', None)



    if not (request.user.is_superuser or (profile and profile.can_view_all_audit_logs())):



        messages.error(request, "مشاهده سیاهه جامع ممیزی مختص مدیر ارشد سامانه و رئیس مسکن می‌باشد.")



        return redirect("dossier_list")







    query = request.GET.get("q", "").strip()
    archive_num = (request.GET.get("archive_number") or request.GET.get("archive") or "").strip()

    field_changes = DossierFieldChangeLog.objects.select_related("dossier").order_by("-timestamp")
    signature_logs = WorkflowSignatureLog.objects.select_related("dossier").order_by("-timestamp")

    if archive_num:
        try:
            num = int(archive_num)
            field_changes = field_changes.filter(
                models.Q(dossier__archive_number=num) | models.Q(dossier__id=num)
            )
            signature_logs = signature_logs.filter(
                models.Q(dossier__archive_number=num) | models.Q(dossier__id=num)
            )
        except ValueError:
            pass







    if query:



        field_changes = field_changes.filter(



            models.Q(field_name__icontains=query) |



            models.Q(field_label__icontains=query) |



            models.Q(changed_by__icontains=query) |



            models.Q(old_value__icontains=query) |



            models.Q(new_value__icontains=query) |
            models.Q(dossier__full_name__icontains=query) |
            models.Q(dossier__national_id__icontains=query)
        )



        signature_logs = signature_logs.filter(



            models.Q(actor__icontains=query) |



            models.Q(action_label__icontains=query) |



            models.Q(notes__icontains=query) |
            models.Q(dossier__full_name__icontains=query) |
            models.Q(dossier__national_id__icontains=query)
        )







    context = {



        "field_changes": field_changes[:500],



        "signature_logs": signature_logs[:500],



        "total_field_changes": field_changes.count(),



        "total_signature_logs": signature_logs.count(),



        "query": query,



        "archive_number": archive_num,



    }



    return render(request, "admin/audit_logs.html", context)











# =========================================================================



# Excel Bulk Import & Update Management Views (Admin Only)



# =========================================================================







def _check_admin_access(user):



    if not user.is_authenticated:



        return False



    if user.is_superuser or user.is_staff:



        return True



    profile = getattr(user, 'profile', None)



    if profile and (profile.is_housing_chief or profile.organization == "system" or profile.allowed_stages == "all"):



        return True



    return False







@login_required



def excel_template_create_view(request):

    """Download Excel template for adding new dossiers."""

    if not _check_admin_access(request.user):

        messages.error(request, "دسترسی غیرمجاز: این قابلیت صرفاً مختص مدیر ارشد سامانه و رئیس مسکن می‌باشد.")

        return redirect("dossier_list")

    from .excel_utils import generate_create_template

    buf = generate_create_template()

    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    resp["Content-Disposition"] = 'attachment; filename="MaskanYar_Template_Create.xlsx"'

    return resp



def excel_template_update_view(request):

    """Download Excel template for bulk-updating existing dossiers by national_id."""

    if not _check_admin_access(request.user):

        messages.error(request, "دسترسی غیرمجاز: این قابلیت صرفاً مختص مدیر ارشد سامانه و رئیس مسکن می‌باشد.")

        return redirect("dossier_list")

    from .excel_utils import generate_update_template

    buf = generate_update_template()

    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    resp["Content-Disposition"] = 'attachment; filename="MaskanYar_Template_Update.xlsx"'

    return resp



def excel_template_group_sign_view(request):

    """Download Excel template for group signing."""

    if not request.user.is_authenticated:

        messages.error(request, "ورود به سامانه الزامی است.")

        return redirect("login")

    from .excel_utils import generate_group_sign_template

    buf = generate_group_sign_template()

    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    resp["Content-Disposition"] = 'attachment; filename="MaskanYar_Template_GroupSign.xlsx"'

    return resp



def excel_template_swap_view(request):

    """Download Excel template for spouse swapping."""

    if not _check_admin_access(request.user):

        messages.error(request, "دسترسی غیرمجاز: این قابلیت صرفاً مختص مدیر ارشد سامانه و رئیس مسکن می‌باشد.")

        return redirect("dossier_list")

    from .excel_utils import generate_spouse_swap_template

    buf = generate_spouse_swap_template()

    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    resp["Content-Disposition"] = 'attachment; filename="MaskanYar_Template_SpouseSwap.xlsx"'

    return resp



def excel_upload_create_view(request):

    """Upload Excel file to create new dossiers."""

    if not _check_admin_access(request.user):

        return JsonResponse({"success": False, "error": "دسترسی غیرمجاز: مختص مدیر ارشد سامانه و رئیس مسکن."}, status=403)

    if request.method != "POST":

        if request.headers.get("x-requested-with") != "XMLHttpRequest" and "application/json" not in request.headers.get("Accept", ""):

            return redirect("/excel-hub/?tab=create")

        return JsonResponse({"success": False, "error": "متد غیرمجاز است. ارسال فایل اکسل صرفاً از طریق متد POST امکان‌پذیر است."}, status=405)

    

    excel_file = request.FILES.get("file") or request.FILES.get("excel_file")

    if not excel_file:

        return JsonResponse({"success": False, "error": "هیچ فایل اکسلی ارسال نشده است."}, status=400)

    

    is_preview = request.POST.get("preview") in ["true", "1", True]

    task_id = request.POST.get("task_id") or request.GET.get("task_id")

    try:

        from .excel_utils import process_excel_create

        res = process_excel_create(excel_file, user=request.user, preview=is_preview, task_id=task_id)

        return JsonResponse(res)

    except Exception as e:

        return JsonResponse({"success": False, "error": f"خطا در پردازش فایل اکسل: {str(e)}"}, status=500)



def excel_upload_update_view(request):

    """Upload Excel file to bulk-update dossiers matched by national_id."""

    if not _check_admin_access(request.user):

        return JsonResponse({"success": False, "error": "دسترسی غیرمجاز: مختص مدیر ارشد سامانه و رئیس مسکن."}, status=403)

    if request.method != "POST":

        if request.headers.get("x-requested-with") != "XMLHttpRequest" and "application/json" not in request.headers.get("Accept", ""):

            return redirect("/excel-hub/?tab=update")

        return JsonResponse({"success": False, "error": "متد غیرمجاز است. ارسال فایل اکسل صرفاً از طریق متد POST امکان‌پذیر است."}, status=405)

    

    excel_file = request.FILES.get("file") or request.FILES.get("excel_file")

    if not excel_file:

        return JsonResponse({"success": False, "error": "هیچ فایل اکسلی ارسال نشده است."}, status=400)

    

    is_preview = request.POST.get("preview") in ["true", "1", True]

    task_id = request.POST.get("task_id") or request.GET.get("task_id")

    try:

        from .excel_utils import process_excel_update

        res = process_excel_update(excel_file, user=request.user, preview=is_preview, task_id=task_id)

        return JsonResponse(res)

    except Exception as e:

        return JsonResponse({"success": False, "error": f"خطا در پردازش فایل اکسل: {str(e)}"}, status=500)



def excel_upload_group_sign_view(request):

    """Upload Excel file for group electronic signing."""

    if not request.user.is_authenticated:

        return JsonResponse({"success": False, "error": "ورود به سامانه الزامی است."}, status=401)

    if request.method != "POST":

        if request.headers.get("x-requested-with") != "XMLHttpRequest" and "application/json" not in request.headers.get("Accept", ""):

            return redirect("/excel-hub/?tab=group_sign")

        return JsonResponse({"success": False, "error": "متد غیرمجاز است. ارسال فایل اکسل صرفاً از طریق متد POST امکان‌پذیر است."}, status=405)

    

    excel_file = request.FILES.get("file") or request.FILES.get("excel_file")

    if not excel_file:

        return JsonResponse({"success": False, "error": "هیچ فایل اکسلی ارسال نشده است."}, status=400)

    

    is_preview = request.POST.get("preview") in ["true", "1", True]

    task_id = request.POST.get("task_id") or request.GET.get("task_id")

    try:

        from .excel_utils import process_excel_group_sign

        res = process_excel_group_sign(excel_file, user=request.user, preview=is_preview, task_id=task_id)

        return JsonResponse(res)

    except Exception as e:

        return JsonResponse({"success": False, "error": f"خطا در پردازش فایل اکسل: {str(e)}"}, status=500)



def excel_upload_swap_view(request):

    """Upload Excel file for spouse swapping."""

    if not _check_admin_access(request.user):

        return JsonResponse({"success": False, "error": "دسترسی غیرمجاز: مختص مدیر ارشد سامانه و رئیس مسکن."}, status=403)

    if request.method != "POST":

        if request.headers.get("x-requested-with") != "XMLHttpRequest" and "application/json" not in request.headers.get("Accept", ""):

            return redirect("/excel-hub/?tab=swap")

        return JsonResponse({"success": False, "error": "متد غیرمجاز است. ارسال فایل اکسل صرفاً از طریق متد POST امکان‌پذیر است."}, status=405)

    

    excel_file = request.FILES.get("file") or request.FILES.get("excel_file")

    if not excel_file:

        return JsonResponse({"success": False, "error": "هیچ فایل اکسلی ارسال نشده است."}, status=400)

    

    is_preview = request.POST.get("preview") in ["true", "1", True]

    task_id = request.POST.get("task_id") or request.GET.get("task_id")

    try:

        from .excel_utils import process_excel_spouse_swap

        res = process_excel_spouse_swap(excel_file, user=request.user, preview=is_preview, task_id=task_id)

        return JsonResponse(res)

    except Exception as e:

        return JsonResponse({"success": False, "error": f"خطا در پردازش فایل اکسل: {str(e)}"}, status=500)



def excel_upload_progress_view(request):

    """Return real-time progress of an Excel upload task from Django cache."""

    if not request.user.is_authenticated:

        return JsonResponse({"status": "unauthenticated"}, status=401)

    task_id = request.GET.get("task_id") or request.POST.get("task_id")

    if not task_id:

        return JsonResponse({"status": "unknown"})

    try:

        from django.core.cache import cache

        data = cache.get(f"excel_task_{task_id}")

        if not data:

            return JsonResponse({"status": "waiting", "message": "در انتظار آغاز پردازش سرور...", "percent": 0})

        return JsonResponse({"status": "ok", **data})

    except Exception as e:

        return JsonResponse({"status": "error", "error": str(e)})



def excel_report_download_view(request, report_id):

    """Download failure and spouse match report."""

    if not request.user.is_authenticated:

        return HttpResponse("ورود به سامانه الزامی است.", status=401)

    from .excel_utils import get_report_file_path

    fpath = get_report_file_path(str(report_id), request.user.id)

    if not fpath or not os.path.exists(fpath):

        raise Http404("فایل گزارش یافت نشد یا منقضی گردیده است.")

    f = open(fpath, "rb")

    resp = FileResponse(f, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    resp["Content-Disposition"] = f'attachment; filename="MaskanYar_Report_{report_id}.xlsx"'

    return resp



def _parse_filter_date(raw):

    """Parse YYYY/MM/DD or YYYY-MM-DD (Jalali or Gregorian) into a Gregorian date, or None."""

    if not raw:

        return None

    import datetime

    import jdatetime

    s = normalize_digits(raw, "ascii").replace("-", "/").strip()

    try:

        y, m, d = [int(p) for p in s.split("/")]

    except ValueError:

        return None

    try:

        if y < 1700:

            return jdatetime.date(y, m, d).togregorian()

        return datetime.date(y, m, d)

    except ValueError:

        return None





def excel_export_all_view(request):



    """



    Export dossiers with filtering of stage, date range (Jalali/Gregorian), and search query.



    Admins have full visibility; standard users are scoped to their allowed stages.



    """



    from .excel_service import generate_dossiers_export



    from django.db.models import Q







    profile = getattr(request.user, 'profile', None)



    is_admin = request.user.is_superuser or bool(profile and (profile.is_housing_chief or profile.allowed_stages == 'all'))







    query = request.GET.get("q", "").strip()



    stage_val = request.GET.get("stage", "").strip()



    from_date_raw = request.GET.get("from_date", "").strip()



    to_date_raw = request.GET.get("to_date", "").strip()







    qs = HousingDossier.objects.all().order_by("-archive_number")







    if not is_admin:



        allowed = profile.get_allowed_stages_list() if profile else []



        if allowed:



            qs = qs.filter(current_stage__in=allowed, is_locked=False)



        else:



            qs = qs.none()







    if query:



        q_filter = (



            Q(national_id__icontains=query)



            | Q(full_name__icontains=query)



            | Q(spouse_national_id__icontains=query)



            | Q(spouse_full_name__icontains=query)



            | Q(project__icontains=query)



            | Q(site__icontains=query)



            | Q(block_name__icontains=query)



            | Q(applicant_phone__icontains=query)



        )



        q_digits = re.sub(r"\D", "", query)

        if q_digits and len(q_digits) <= 10:

            q_filter |= Q(national_id__icontains=q_digits.zfill(10)) | Q(spouse_national_id__icontains=q_digits.zfill(10))

            if q_digits.lstrip("0"):

                q_filter |= Q(national_id__icontains=q_digits.lstrip("0")) | Q(spouse_national_id__icontains=q_digits.lstrip("0"))



        if query.isdigit():



            q_filter |= Q(archive_number=int(query))



        qs = qs.filter(q_filter)







    if stage_val and stage_val.isdigit():



        stg = int(stage_val)



        if is_admin or (profile and profile.can_action_stage(stg)):



            qs = qs.filter(current_stage=stg)







    from_date = _parse_filter_date(from_date_raw)



    if from_date:



        qs = qs.filter(created_at__date__gte=from_date)







    to_date = _parse_filter_date(to_date_raw)



    if to_date:



        qs = qs.filter(created_at__date__lte=to_date)







    categories = request.GET.getlist("cat")

    return generate_dossiers_export(qs, selected_categories=categories)







@csrf_exempt



@login_required(login_url='login')



def upload_dossier_signature_view(request, pk):



    """



    Handles uploading a signature/stamp image for one of the 14 official archival signature slots.



    Enforces role/stage permission matrix: users can only upload for slots related to them.



    """



    if request.method != "POST":



        return HttpResponseBadRequest("فقط درخواست POST مجاز است.")







    dossier = _get_dossier_by_pk(pk)



    profile = getattr(request.user, 'profile', None)



    is_chief_or_admin = request.user.is_superuser or (profile and profile.is_housing_chief)



    if dossier.is_locked and not is_chief_or_admin:



        return JsonResponse({"status": "error", "message": "این پرونده نهایی و بایگانی قطعی شده است و تغییرات در آن مسدود می‌باشد."}, status=400)







    slot_key = request.POST.get("slot_key", "").strip()



    if slot_key not in SLOT_TITLES:



        return JsonResponse({"status": "error", "message": f"جایگاه امضای «{slot_key}» نامعتبر است."}, status=400)







    # Permission check: user can only upload signature for what is related to them (or admin/chief)



    if not can_user_upload_signature(request.user, slot_key):



        return JsonResponse({



            "status": "error",



            "message": f"شما دسترسی مجاز برای بارگذاری امضا در جایگاه «{SLOT_TITLES.get(slot_key)}» را ندارید."



        }, status=403)







    profile = getattr(request.user, 'profile', None)



    uploader_name = profile.full_name if profile and profile.full_name else (request.user.get_full_name() or request.user.username)



    signer_name = request.POST.get("signer_name", "").strip() or uploader_name



    signer_title = request.POST.get("signer_title", "").strip() or (profile.role_title if profile else "کارشناس مسئول")



    



    import jdatetime



    try:



        now_jalali = jdatetime.datetime.now().strftime("%Y/%m/%d %H:%M")



    except Exception:



        now_jalali = timezone.now().strftime("%Y/%m/%d %H:%M")



    



    signed_date = request.POST.get("signed_date", "").strip() or now_jalali







    uploaded_file = request.FILES.get("signature_file")



    signature_base64 = request.POST.get("signature_base64", "").strip()







    sig_obj, _ = DossierSignature.objects.get_or_create(dossier=dossier, slot_key=slot_key)



    sig_obj.signer_name = signer_name



    sig_obj.signer_title = signer_title



    sig_obj.signed_date = signed_date



    sig_obj.uploaded_by = uploader_name







    if uploaded_file or (signature_base64 and signature_base64.startswith("data:image")):



        try:



            from PIL import Image



            from io import BytesIO



            import base64



            from django.core.files.base import ContentFile



            if uploaded_file:



                raw_img = Image.open(uploaded_file)



            else:



                _, imgstr = signature_base64.split(';base64,', 1)



                raw_img = Image.open(BytesIO(base64.b64decode(imgstr)))



            norm_img = _normalize_signature_image(raw_img)



            if norm_img is not None:



                buf = BytesIO()



                norm_img.save(buf, format="PNG", compress_level=4)



                buf.seek(0)



                file_name = f"sig_{dossier.archive_number or dossier.id}_{slot_key}.png"



                sig_obj.signature_image.save(file_name, ContentFile(buf.getvalue()), save=False)



            elif uploaded_file:



                sig_obj.signature_image = uploaded_file



        except Exception as e:



            logger.warning(f"Error normalizing signature image for dossier {dossier.archive_number}: {e}")



            if uploaded_file:



                sig_obj.signature_image = uploaded_file







    sig_obj.save()







    img_url = sig_obj.signature_image.url if sig_obj.signature_image else ""







    return JsonResponse({



        "status": "success",



        "message": f"امضای «{SLOT_TITLES.get(slot_key)}» با موفقیت ذخیره و در شناسنامه بایگانی درج گردید.",



        "slot_key": slot_key,



        "image_url": img_url,



        "signer_name": sig_obj.signer_name,



        "signed_date": sig_obj.signed_date



    })











# ==================================================================================================



# BANK LETTER SENDER COMPONENT (ارسال دسته جمعی نامه معرفی متقاضیان به بانک مسکن)



# ==================================================================================================







def split_persian_name(full_name):



    if not full_name:



        return ("", "")



    parts = full_name.strip().split()



    if not parts:



        return ("", "")



    if len(parts) == 1:



        return (parts[0], "")



    if parts[0] in ["سید", "سیده", "میر", "حاج", "حاجیه"] and len(parts) >= 2:



        return (" ".join(parts[:2]), " ".join(parts[2:]))



    return (parts[0], " ".join(parts[1:]))







@login_required(login_url='login')



def project_bank_mapping_api(request):



    """



    API to fetch and update Project-to-Bank mappings for all 96 projects.



    """



    profile = getattr(request.user, 'profile', None)



    is_chief_or_admin = request.user.is_superuser or request.user.is_staff or (profile and profile.is_housing_chief)



    can_action_bank = profile and (profile.can_action_stage(6) or profile.can_action_stage(10))



    if not (is_chief_or_admin or can_action_bank):



        return JsonResponse({"status": "error", "message": "دسترسی غیرمجاز."}, status=403)







    if request.method == "POST":



        try:



            body = json.loads(request.body.decode("utf-8")) if request.body else {}



        except Exception:



            body = request.POST







        mappings = body.get("mappings")



        if mappings and isinstance(mappings, list):



            updated = 0



            for item in mappings:



                p = (item.get("project_name") or "").strip()



                b = (item.get("bank_code") or "maskan").strip()



                if p and b in ["maskan", "melli", "mellat", "saderat", "tejarat"]:



                    ProjectBankMapping.objects.update_or_create(



                        project_name=p,



                        defaults={"bank_code": b}



                    )



                    updated += 1



            return JsonResponse({"status": "success", "message": f"تخصیص {updated} پروژه به بانک‌های عامل با موفقیت ذخیره شد."})







        project_name = (body.get("project_name") or "").strip()



        bank_code = (body.get("bank_code") or "").strip()



        if not project_name or bank_code not in ["maskan", "melli", "mellat", "saderat", "tejarat"]:



            return JsonResponse({"status": "error", "message": "اطلاعات نامعتبر است."}, status=400)







        mapping_obj, _ = ProjectBankMapping.objects.update_or_create(



            project_name=project_name,



            defaults={"bank_code": bank_code}



        )



        return JsonResponse({



            "status": "success",



            "message": f"پروژه «{project_name}» به {mapping_obj.get_bank_code_display()} تخصیص داده شد.",



            "project_name": project_name,



            "bank_code": bank_code,



            "bank_name": mapping_obj.get_bank_code_display()



        })







    # GET: return all 96 projects mappings



    from django.db.models import Count



    all_projects = sorted(list(set(p.strip() for p in HousingDossier.objects.values_list("project", flat=True) if p and p.strip())))



    existing_maps = {m.project_name: m.bank_code for m in ProjectBankMapping.objects.all()}



    proj_counts = dict(HousingDossier.objects.values("project").annotate(c=Count("id")).values_list("project", "c"))







    result = []



    for p in all_projects:



        b_code = existing_maps.get(p, "maskan")



        result.append({



            "project_name": p,



            "bank_code": b_code,



            "bank_name": ProjectBankMapping.BANK_NAMES.get(b_code, "بانک مسکن"),



            "dossier_count": proj_counts.get(p, 0)



        })







    return JsonResponse({"status": "success", "projects": result, "total": len(result)})











def _serialize_bank_letter_dossier(d, b_code, b_name, include_financials=False):



    fn, ln = split_persian_name(d.full_name)



    data = {



        "id": d.id,



        "archive_number": d.archive_number or d.id,
        "display_number": d.display_number,
        "url_pk": d.url_pk,



        "national_id": d.national_id or "",



        "first_name": fn,



        "last_name": ln,



        "full_name": d.full_name or "",



        "selection_rank": d.selection_rank or "-",



        "applicant_phone": d.applicant_phone or "",



        "block_code": d.block_code or d.block_name or "-",



        "floor_number": d.floor_number or "-",



        "unit_code": d.unit_number or d.unit_code or "-",



        "unit_number": d.unit_number or d.unit_code or "-",



        "parking_area": str(d.parking_area or "-"),



        "parking_number": str(d.parking_number or "-"),



        "storage_area": str(d.storage_area or "-"),



        "storage_number": str(d.storage_number or "-"),



        "bedroom_count": str(d.bedroom_count or "-"),



        "common_area": str(d.common_area or "-"),



        "net_unit_area": str(d.net_unit_area or "-"),



        "unit_direction": d.unit_direction or ("شمالی" if is_villa_construction(d.site, d.construction_type) else "-"),



        "total_area": str(d.total_area or "-"),



        "project": d.project or "",



        "site": d.site or "",



        "bank_code": b_code,



        "bank_name": b_name,



        "current_stage": d.current_stage,



        "current_stage_title": d.current_stage_title,



        "is_sent_to_bank": d.is_sent_to_bank,



        "is_equity_funded": d.is_equity_funded,



        "is_added_to_bank_shipment_list": d.is_added_to_bank_shipment_list,

        "bank_letter_number": d.bank_letter_number if d.is_sent_to_bank else "",

        "bank_letter_date": d.bank_letter_date if d.is_sent_to_bank else "",



        "decile_loan_amount": d.decile_loan_amount or 0,



        "decile_loan_bank": d.decile_loan_bank or "",



        "decile_bank_letter_number": d.decile_bank_letter_number or "",



        "decile_bank_letter_date": d.decile_bank_letter_date or "",



    }



    if include_financials:



        base_cost = d.base_cost_without_loan or 0



        total_loans = (d.fund_loan_amount or 0) + (d.decile_loan_amount or 0)



        is_funded = (total_loans >= base_cost and base_cost > 0) or d.is_equity_funded or d.is_sent_to_bank or (d.current_stage >= 6)



        data.update({



            "is_fully_funded": is_funded,



            "base_cost_without_loan": base_cost,



            "total_loans": total_loans,



            "applicant_equity": d.applicant_equity,



        })



    return data





@login_required(login_url='login')



def bank_letter_sender_view(request):



    """



    Admin component to prepare, preview and send official Bank Introduction Letter



    and Decile Bank Letter (نامه بانک دهک) batches.



    """



    profile = getattr(request.user, 'profile', None)



    is_chief_or_admin = request.user.is_superuser or request.user.is_staff or (profile and profile.is_housing_chief)



    can_action_bank = profile and (profile.can_action_stage(6) or profile.can_action_stage(10))



    can_action_decile_bank = profile and (profile.can_action_stage(17) or profile.can_action_stage(18))



    if not (is_chief_or_admin or can_action_bank or can_action_decile_bank):



        messages.error(request, "دسترسی به بخش ارسال نامه بانک نیازمند مجوز کارشناس بانک، کارشناس دهک یا مدیر سیستم است.")



        return redirect("dossier_list")







    # 96 Distinct Projects from DB and mapping



    mappings = list(ProjectBankMapping.objects.all().order_by("project_name"))



    existing_maps = {m.project_name: m.bank_code for m in mappings}



    existing_meta = {



        m.project_name: {



            "bank_code": m.bank_code,



            "bank_name": m.get_bank_code_display(),



            "branch_code": m.branch_code or "",



            "branch_name": m.branch_name or "",



            "project_code": m.project_code or "",



        }



        for m in mappings



    }



    



    projects = [m.project_name for m in mappings]



    if not projects:



        projects = sorted(list(set(p.strip() for p in HousingDossier.objects.values_list("project", flat=True) if p and p.strip())))







    # Default today Jalali date



    try:



        import jdatetime



        today_jalali = jdatetime.date.today().strftime("%Y/%m/%d")



    except Exception:



        today_jalali = timezone.now().strftime("%Y/%m/%d")







    # Sync sent regular bank letters & decile bank letters into BankLetter archive



    sent_dossiers = HousingDossier.objects.filter(is_sent_to_bank=True).exclude(bank_letter_number="")



    for d in sent_dossiers:



        num = (d.bank_letter_number or d.bank_sent_letter_number or "").strip()



        if num:



            m_bank = existing_meta.get(d.project, {})



            b_code = m_bank.get("bank_code", "maskan")



            b_name = m_bank.get("bank_name", "بانک مسکن")



            bl_obj, _ = BankLetter.objects.get_or_create(



                letter_number=num,



                defaults={



                    "letter_type": "bank",



                    "letter_date": d.bank_letter_date or d.bank_sent_date or today_jalali,



                    "bank_code": b_code,



                    "bank_name": b_name,



                    "project_name": d.project or "پروژه مسکونی",



                    "sender_name": "کارشناس تسهیلات بانکی",



                    "sender_role": "واحد تسهیلات و بانک عامل",



                }



            )



            if bl_obj.letter_type == "bank" and not bl_obj.dossiers.filter(id=d.id).exists():



                bl_obj.dossiers.add(d)







    decile_dossiers_with_letter = HousingDossier.objects.exclude(decile_bank_letter_number="")



    for d in decile_dossiers_with_letter:



        d_num = (d.decile_bank_letter_number or "").strip()



        if d_num:



            m_bank = existing_meta.get(d.project, {})



            b_code = m_bank.get("bank_code", "maskan")



            b_name = (d.decile_loan_bank or "").strip() or m_bank.get("bank_name", "بانک مسکن")



            bl_obj, _ = BankLetter.objects.get_or_create(



                letter_number=d_num,



                defaults={



                    "letter_type": "decile",



                    "letter_date": d.decile_bank_letter_date or today_jalali,



                    "bank_code": b_code,



                    "bank_name": b_name,



                    "project_name": d.project or "پروژه مسکونی",



                    "sender_name": "کارشناس وام دهک",



                    "sender_role": "واحد تسهیلات قرض‌الحسنه دهک",



                }



            )



            if bl_obj.letter_type == "decile" and not bl_obj.dossiers.filter(id=d.id).exists():



                bl_obj.dossiers.add(d)







    # Fetch Letter History



    letters_qs = BankLetter.objects.all().prefetch_related("dossiers").order_by("-created_at", "-id")



    letter_history_list = []



    for l in letters_qs:



        d_objs = list(l.dossiers.all().order_by("archive_number"))



        try:

            import jdatetime

            local_ca = timezone.localtime(l.created_at) if timezone.is_aware(l.created_at) else l.created_at

            dt_jalali = jdatetime.datetime.fromgregorian(datetime=local_ca).strftime("%Y/%m/%d - %H:%M")

        except Exception:

            dt_jalali = l.created_at.strftime("%Y/%m/%d %H:%M") if l.created_at else ""







        l_type = l.letter_type or "bank"



        letter_history_list.append({



            "id": l.id,



            "letter_type": l_type,



            "letter_type_display": "نامه بانک دهک" if l_type == "decile" else "نامه بانک",



            "status": getattr(l, "status", "FINALIZED"),

            "batch_code": getattr(l, "batch_code", "") or l.letter_number,

            "letter_number": l.letter_number,

            "letter_date": l.letter_date,



            "bank_code": l.bank_code or "maskan",



            "bank_name": l.bank_name or ProjectBankMapping.BANK_NAMES.get(l.bank_code, "بانک عامل"),



            "project_name": l.project_name or (d_objs[0].project if d_objs else "پروژه مسکونی"),



            "sender_name": l.sender_name or "کارشناس تسهیلات",



            "sender_role": l.sender_role or "واحد تسهیلات و بانک مسکن",



            "notes": l.notes or "",



            "created_at_jalali": dt_jalali,



            "dossier_count": len(d_objs),



            "dossier_archives": [d.archive_number for d in d_objs],



            "dossiers": [



                _serialize_bank_letter_dossier(



                    d,



                    existing_meta.get(d.project, {}).get("bank_code", l.bank_code or "maskan"),



                    existing_meta.get(d.project, {}).get("bank_name", l.bank_name or "بانک مسکن"),



                    include_financials=False,



                )



                for d in d_objs



            ]



        })







    # Bank Statistics & Project Mappings JSON



    from django.db.models import Count



    proj_dossier_counts = dict(HousingDossier.objects.values("project").annotate(c=Count("id")).values_list("project", "c"))



    proj_stage6_counts = dict(HousingDossier.objects.filter(current_stage=6).values("project").annotate(c=Count("id")).values_list("project", "c"))



    proj_sent_counts = dict(HousingDossier.objects.filter(is_sent_to_bank=True).values("project").annotate(c=Count("id")).values_list("project", "c"))







    bank_stats = {}



    for code, name in ProjectBankMapping.BANK_CHOICES:



        projs = [m.project_name for m in mappings if m.bank_code == code]



        tot_d = sum(proj_dossier_counts.get(p, 0) for p in projs)



        s6_d = sum(proj_stage6_counts.get(p, 0) for p in projs)



        sent_d = sum(proj_sent_counts.get(p, 0) for p in projs)



        bank_stats[code] = {



            "code": code,



            "name": name,



            "project_count": len(projs),



            "dossier_count": tot_d,



            "stage6_count": s6_d,



            "sent_count": sent_d,



            "projects": projs,



        }







    project_mappings_list = []



    for m in mappings:



        d_count = proj_dossier_counts.get(m.project_name, 0)



        s6_count = proj_stage6_counts.get(m.project_name, 0)



        sent_count = proj_sent_counts.get(m.project_name, 0)



        project_mappings_list.append({



            "project_name": m.project_name,



            "project_code": m.project_code,



            "bank_code": m.bank_code,



            "bank_name": m.get_bank_code_display(),



            "branch_code": m.branch_code,



            "branch_name": m.branch_name,



            "dossier_count": d_count,



            "stage6_count": s6_count,



            "sent_count": sent_count,



        })







    # Active Dossiers: Strictly Stage 6 for regular bank introduction letter; Decile loan eligible (Stages 16/17/18)

    priority_qs = HousingDossier.objects.filter(

        models.Q(current_stage=6) |

        models.Q(is_sent_to_bank=True)

    ).order_by("archive_number")



    decile_qs = HousingDossier.objects.filter(



        models.Q(current_stage__in=[16, 17, 18]) |



        models.Q(decile_loan_amount__gt=0) |



        models.Q(decile_bank_letter_number__gt="")



    ).order_by("archive_number")







    initial_dossiers = []



    seen_ids = set()



    for d in list(priority_qs[:500]) + list(decile_qs[:500]):



        if d.id not in seen_ids:



            seen_ids.add(d.id)



            initial_dossiers.append(d)







    dossiers_json_list = []



    for d in initial_dossiers:



        m_info = existing_meta.get(d.project, {})



        b_code = m_info.get("bank_code", "maskan")



        b_name = m_info.get("bank_name", "بانک مسکن")



        dossiers_json_list.append(_serialize_bank_letter_dossier(d, b_code, b_name, include_financials=True))







    initial_letter = request.GET.get("letter", "").strip()



    req_type = request.GET.get("type", "").strip().lower()



    can_send_bank = bool(is_chief_or_admin or can_action_bank)



    can_send_decile = bool(is_chief_or_admin or can_action_decile_bank)



    default_letter_type = "decile" if (req_type == "decile" or (can_send_decile and not can_send_bank)) else "bank"







    pending_batches_list = [item for item in letter_history_list if item.get("status") == "PENDING"]

    finalized_history_list = [item for item in letter_history_list if item.get("status") != "PENDING"]



    context = {

        "dossiers_json": json.dumps(dossiers_json_list, ensure_ascii=False),

        "letters_history_json": json.dumps(finalized_history_list, ensure_ascii=False),

        "pending_batches_json": json.dumps(pending_batches_list, ensure_ascii=False),

        "pending_batches_count": len(pending_batches_list),

        "project_mappings_json": json.dumps(project_mappings_list, ensure_ascii=False),

        "bank_stats": bank_stats,

        "bank_stats_json": json.dumps(bank_stats, ensure_ascii=False),

        "banks_list": ProjectBankMapping.BANK_CHOICES,

        "letters_count": len(finalized_history_list),

        "projects": projects,

        "projects_count": len(projects),

        "total_dossiers_count": HousingDossier.objects.count(),

        "today_jalali": today_jalali,

        "default_project": projects[0] if projects else "پروژه مسکونی",

        "initial_letter": initial_letter,

        "default_letter_type": default_letter_type,

        "can_send_bank": can_send_bank,

        "can_send_decile": can_send_decile,

    }



    return render(request, "admin/bank_letter_sender.html", context)











@login_required(login_url='login')



def bank_letter_lookup_api(request):



    """



    Looks up dossiers across all 34,000+ records by archive number, national ID, or name



    so the operator can dynamically add records to the bank shipment batch.



    """



    q = request.GET.get("q", "").strip()



    if not q:



        return JsonResponse({"status": "success", "results": []})







    tokens = [t.strip() for t in re.split(r'[\s,،]+', q) if t.strip()]



    if not tokens:



        return JsonResponse({"status": "success", "results": []})







    query = models.Q()



    for tok in tokens:



        if tok.isdigit():



            query |= models.Q(archive_number=int(tok)) | models.Q(national_id__icontains=tok)



        else:



            query |= models.Q(full_name__icontains=tok)







    req_type = request.GET.get("type", "bank").strip().lower()

    if req_type == "decile":

        dossiers = HousingDossier.objects.filter(query).filter(

            models.Q(current_stage__in=[16, 17, 18]) | models.Q(decile_loan_amount__gt=0)

        )[:50]

    else:

        # Strictly stage 6 for regular bank introduction letter

        dossiers = HousingDossier.objects.filter(query).filter(current_stage=6)[:50]



    existing_maps = {m.project_name: (m.bank_code, m.get_bank_code_display()) for m in ProjectBankMapping.objects.all()}







    results = []



    for d in dossiers:



        b_code, b_name = existing_maps.get(d.project, ("maskan", "بانک مسکن"))



        results.append(_serialize_bank_letter_dossier(d, b_code, b_name, include_financials=False))







    return JsonResponse({"status": "success", "results": results})











@login_required(login_url='login')



def bank_letter_submit_api(request):



    """



    Processes the batch Bank Letter or Decile Bank Letter submission:



    - letter_type='bank': Updates is_sent_to_bank, bank_letter_number/date, and advances Stage 6 -> 7.



    - letter_type='decile': Updates decile_bank_letter_number and decile_bank_letter_date without altering Stage 6->7.



    """



    profile = getattr(request.user, 'profile', None)



    is_chief_or_admin = request.user.is_superuser or request.user.is_staff or (profile and profile.is_housing_chief)



    can_action_bank = profile and (profile.can_action_stage(6) or profile.can_action_stage(10))



    can_action_decile_bank = profile and (profile.can_action_stage(17) or profile.can_action_stage(18))







    try:



        body = json.loads(request.body.decode("utf-8")) if request.body else {}



    except Exception:



        body = request.POST







    letter_type = "decile" if (body.get("letter_type") or "bank").strip().lower() == "decile" else "bank"



    if letter_type == "decile":



        if not (is_chief_or_admin or can_action_decile_bank):



            return JsonResponse({"status": "error", "message": "دسترسی ثبت نامه بانک دهک مختص کارشناس مراحل ۱۷ و ۱۸ یا مدیر سیستم است."}, status=403)



    else:



        if not (is_chief_or_admin or can_action_bank):



            return JsonResponse({"status": "error", "message": "دسترسی غیرمجاز."}, status=403)







    archive_numbers = body.get("archive_numbers") or []
    raw_letter_number = (body.get("letter_number") or "").strip()
    letter_date = (body.get("letter_date") or "").strip()
    notes = (body.get("notes") or "").strip()
    bank_code = (body.get("bank_code") or "").strip()
    actor_name = profile.full_name if profile and profile.full_name else request.user.username
    actor_role = profile.role_title if profile and profile.role_title else "کارشناس تسهیلات بانکی"

    action = (body.get("action") or "").strip().lower()



    if action == "cancel_batch":

        batch_id = body.get("batch_id")

        try:

            batch = BankLetter.objects.get(id=batch_id)

        except (BankLetter.DoesNotExist, ValueError):

            return JsonResponse({"status": "error", "message": "محموله مورد نظر یافت نشد."}, status=404)

        if batch.status != "PENDING":

            return JsonResponse({"status": "error", "message": "فقط محموله‌های در انتظار شماره نامه قابل لغو هستند."}, status=400)

        

        for d in batch.dossiers.all():

            d.is_added_to_bank_shipment_list = False

            d.save(update_fields=["is_added_to_bank_shipment_list", "updated_at"])

        

        b_code = batch.batch_code or batch.letter_number

        batch.delete()

        return JsonResponse({

            "status": "success",

            "message": f"محموله «{b_code}» با موفقیت لغو شد و پرونده‌ها مجدداً در کارتابل آماده دسته‌بندی قرار گرفتند."

        })



    if action == "finalize_batch":

        batch_id = body.get("batch_id")

        try:

            batch = BankLetter.objects.get(id=batch_id)

        except (BankLetter.DoesNotExist, ValueError):

            return JsonResponse({"status": "error", "message": "محموله مورد نظر یافت نشد."}, status=404)

        

        if not raw_letter_number:

            return JsonResponse({"status": "error", "message": "شماره رسمی نامه دبیرخانه / بانک الزامی است."}, status=400)

        if not letter_date:

            return JsonResponse({"status": "error", "message": "تاریخ نامه بانک الزامی است."}, status=400)

        

        if BankLetter.objects.filter(letter_number=raw_letter_number).exclude(id=batch.id).exists():

            return JsonResponse({"status": "error", "message": f"شماره نامه «{raw_letter_number}» قبلاً در سامانه ثبت شده است."}, status=400)

        

        batch.letter_number = raw_letter_number

        batch.letter_date = letter_date

        batch.status = "FINALIZED"

        if notes:

            batch.notes = notes

        batch.sender_name = actor_name

        batch.sender_role = actor_role

        batch.save()



        dossiers_in_batch = list(batch.dossiers.all())

        for d in dossiers_in_batch:

            from_stage_str = f"مرحله {d.current_stage}: {d.current_stage_title}"

            d.is_sent_to_bank = True

            d.bank_letter_number = raw_letter_number

            d.bank_letter_date = letter_date

            d.bank_sent_letter_number = raw_letter_number

            d.bank_sent_date = letter_date

            if d.current_stage == 6 and batch.letter_type == "bank":

                d.current_stage = 7

                to_stage_str = "مرحله ۷: اسکن مدارک و دفترچه اقساط"

            else:

                to_stage_str = from_stage_str

            d.save()



            WorkflowSignatureLog.objects.create(

                dossier=d,

                from_stage=from_stage_str,

                to_stage=to_stage_str,

                actor=actor_name,

                role=actor_role,

                action="BANK_LETTER",

                action_label=f"ثبت شماره نامه معرفی به {batch.bank_name}",

                notes=f"نامه معرفی به {batch.bank_name} صادره به شماره {raw_letter_number} مورخ {letter_date}. {notes}".strip(),

                signature_hash=f"BANK-LETTER-{d.archive_number}-{raw_letter_number}",

            )



        return JsonResponse({

            "status": "success",

            "action": "batch_finalized",

            "batch_id": batch.id,

            "letter_number": raw_letter_number,

            "letter_date": letter_date,

            "updated_count": len(dossiers_in_batch),

            "letter": {

                "id": batch.id,

                "letter_type": batch.letter_type,

                "letter_type_display": "نامه بانک دهک" if batch.letter_type == "decile" else "نامه بانک",

                "status": "FINALIZED",

                "batch_code": batch.batch_code,

                "letter_number": raw_letter_number,

                "letter_date": letter_date,

                "bank_code": batch.bank_code or "maskan",

                "bank_name": batch.bank_name,

                "project_name": batch.project_name or "پروژه‌های مسکونی",

                "sender_name": actor_name,

                "sender_role": actor_role,

                "notes": batch.notes or "",

                "created_at_jalali": letter_date,

                "dossier_count": len(dossiers_in_batch),

                "dossier_archives": [d.archive_number for d in dossiers_in_batch],

                "dossiers": [

                    {

                        "archive_number": d.archive_number,

                        "full_name": d.full_name,

                        "national_id": d.national_id,

                        "project": d.project,

                        "block_code": d.block_code,

                        "unit_number": d.unit_number or d.unit_code,

                        "unit_code": d.unit_number or d.unit_code,

                        "applicant_phone": d.applicant_phone,

                        "total_area": float(d.total_area) if d.total_area else 0,

                    }

                    for d in dossiers_in_batch

                ]

            },

            "message": f"شماره نامه {raw_letter_number} مورخ {letter_date} برای محموله ثبت شد و {len(dossiers_in_batch)} پرونده به مرحله ۷ منتقل شدند."

        })



    clean_archives = []

    for item in archive_numbers:

        try:

            clean_archives.append(int(str(item).strip()))

        except ValueError:

            continue



    if not clean_archives:

        return JsonResponse({"status": "error", "message": "هیچ پرونده‌ای انتخاب نشده است."}, status=400)



    dossiers = HousingDossier.objects.filter(models.Q(archive_number__in=clean_archives) | models.Q(id__in=clean_archives))

    if not dossiers.exists():

        return JsonResponse({"status": "error", "message": "هیچ پرونده معتبری برای ثبت یافت نشد."}, status=400)



    if letter_type == "bank":

        # Strictly enforce stage 6 for regular bank introduction letter

        non_stage6 = [d.display_number for d in dossiers if d.current_stage != 6]

        if non_stage6:

            return JsonResponse({

                "status": "error",

                "message": f"ارسال نامه معرفی به بانک فقط برای متقاضیان مرحله ۶ مجاز است. پرونده‌های {non_stage6[:5]} در مرحله ۶ نیستند."

            }, status=400)



    bank_name = ProjectBankMapping.BANK_NAMES.get(bank_code, "")

    if not bank_name:

        first_d = dossiers.first()

        if first_d and first_d.project:

            m = ProjectBankMapping.objects.filter(project_name=first_d.project).first()

            if m:

                bank_code = m.bank_code

                bank_name = m.get_bank_code_display()

    if not bank_name:

        bank_name = "بانک عامل"



    first_dossier = dossiers.first()

    project_title = first_dossier.project if first_dossier and first_dossier.project else "پروژه‌های مسکونی"



    import jdatetime

    today_j = jdatetime.date.today().strftime('%Y/%m/%d')



    if action == "create_batch":

        today_slug = today_j.replace('/', '')

        batch_seq = BankLetter.objects.filter(batch_code__startswith=f"BATCH-{today_slug}").count() + 1

        batch_code = f"BATCH-{today_slug}-{batch_seq:02d}"

        batch_title = f"محموله {bank_name} ({today_j} - دسته {batch_seq})"

        while BankLetter.objects.filter(letter_number=batch_code).exists():

            batch_seq += 1

            batch_code = f"BATCH-{today_slug}-{batch_seq:02d}"

            batch_title = f"محموله {bank_name} ({today_j} - دسته {batch_seq})"



        batch = BankLetter.objects.create(

            letter_type=letter_type,

            status="PENDING",

            batch_code=batch_code,

            letter_number=batch_code,

            letter_date="",

            bank_code=bank_code,

            bank_name=bank_name,

            project_name=project_title,

            sender_user=request.user,

            sender_name=actor_name,

            sender_role=actor_role,

            notes=notes or batch_title,

        )

        batch.dossiers.set(dossiers)



        for d in dossiers:

            d.is_added_to_bank_shipment_list = True

            d.bank_shipment_list_added_at = timezone.now()

            d.is_sent_to_bank = False

            d.bank_letter_number = ""

            d.bank_letter_date = ""

            d.save(update_fields=["is_added_to_bank_shipment_list", "bank_shipment_list_added_at", "is_sent_to_bank", "bank_letter_number", "bank_letter_date", "updated_at"])



        return JsonResponse({

            "status": "success",

            "action": "batch_created",

            "batch_id": batch.id,

            "batch_code": batch.batch_code,

            "batch_title": batch_title,

            "bank_name": bank_name,

            "project_name": project_title,

            "dossier_count": dossiers.count(),

            "batch": {

                "id": batch.id,

                "letter_type": letter_type,

                "status": "PENDING",

                "batch_code": batch.batch_code,

                "letter_number": batch.batch_code,

                "letter_date": "",

                "bank_code": bank_code,

                "bank_name": bank_name,

                "project_name": project_title,

                "sender_name": actor_name,

                "sender_role": actor_role,

                "notes": notes or batch_title,

                "created_at_jalali": today_j,

                "dossier_count": dossiers.count(),

                "dossier_archives": [d.archive_number for d in dossiers],

                "dossiers": [

                    {

                        "archive_number": d.archive_number,

                        "full_name": d.full_name,

                        "national_id": d.national_id,

                        "project": d.project,

                        "block_code": d.block_code,

                        "unit_number": d.unit_number or d.unit_code,

                        "unit_code": d.unit_number or d.unit_code,

                        "applicant_phone": d.applicant_phone,

                        "total_area": float(d.total_area) if d.total_area else 0,

                    }

                    for d in dossiers

                ]

            },

            "message": f"محموله «{batch_title}» با {dossiers.count()} پرونده با موفقیت ایجاد شد و در کارتابل «محموله‌های در انتظار شماره نامه» قرار گرفت."

        })



    # Direct finalization (when letter_number is provided)

    letter_number = raw_letter_number

    if not letter_number:

        batch_cnt = BankLetter.objects.count() + 1

        prefix = "معرفی به بانک دهک" if letter_type == "decile" else "معرفی به بانک"

        letter_number = f"{prefix} ({today_j} - دسته {batch_cnt})"



    if not letter_date:

        letter_date = today_j



    if BankLetter.objects.filter(letter_number=letter_number).exclude(letter_type=letter_type).exists():

        return JsonResponse({"status": "error", "message": "این شماره نامه قبلاً برای نوع نامه دیگری ثبت شده است."}, status=400)







    updated_count = 0



    updated_archives = []







    actor_name = profile.full_name if profile and profile.full_name else request.user.username



    actor_role = profile.role_title if profile and profile.role_title else "کارشناس تسهیلات بانکی"







    bank_name = ProjectBankMapping.BANK_NAMES.get(bank_code, "")



    if not bank_name:



        first_d = dossiers.first()



        if first_d and first_d.project:



            m = ProjectBankMapping.objects.filter(project_name=first_d.project).first()



            if m:



                bank_code = m.bank_code



                bank_name = m.get_bank_code_display()



    if not bank_name:



        bank_name = "بانک عامل"







    for d in dossiers:



        from_stage_str = f"مرحله {d.current_stage}: {d.current_stage_title}"



        if letter_type == "decile":



            d.decile_bank_letter_number = raw_letter_number or letter_number



            d.decile_bank_letter_date = letter_date



            to_stage_str = from_stage_str



            d.save(update_fields=["decile_bank_letter_number", "decile_bank_letter_date", "updated_at"])



            action_label = f"صدور نامه بانک دهک ({d.decile_loan_bank or bank_name})"



            action_notes = f"نامه راه و شهرسازی به بانک دهک به شماره {d.decile_bank_letter_number} مورخ {letter_date}. {notes}".strip()



            sig_hash = f"DECILE-BANK-LETTER-{d.archive_number}-{letter_number}"



        else:



            d.is_sent_to_bank = True



            d.bank_letter_number = raw_letter_number



            d.bank_letter_date = (body.get("letter_date") or "").strip()



            d.bank_sent_letter_number = letter_number



            d.bank_sent_date = letter_date



            d.is_added_to_bank_shipment_list = True



            d.bank_shipment_list_added_at = timezone.now()



            if d.current_stage == 6:



                d.current_stage = 7



                to_stage_str = "مرحله ۷: اسکن مدارک و دفترچه اقساط"



            else:



                to_stage_str = from_stage_str



            d.save()



            action_label = f"ارسال نامه معرفی به {bank_name}"



            action_notes = f"نامه معرفی به {bank_name} صادره به شماره {letter_number} مورخ {letter_date}. {notes}".strip()



            sig_hash = f"BANK-LETTER-{d.archive_number}-{letter_number}"







        updated_count += 1



        updated_archives.append(d.archive_number)







        WorkflowSignatureLog.objects.create(



            dossier=d,



            from_stage=from_stage_str,



            to_stage=to_stage_str,



            actor=actor_name,



            role=actor_role,



            action="BANK_LETTER",



            action_label=action_label,



            notes=action_notes,



            signature_hash=sig_hash,



        )







    first_dossier = dossiers.first()



    project_title = first_dossier.project if first_dossier and first_dossier.project else "پروژه‌های مسکونی"



    bank_letter, created = BankLetter.objects.get_or_create(



        letter_number=letter_number,



        defaults={



            "letter_type": letter_type,



            "letter_date": letter_date,



            "bank_code": bank_code,



            "bank_name": bank_name,



            "project_name": project_title,



            "sender_user": request.user,



            "sender_name": actor_name,



            "sender_role": actor_role,



            "notes": notes,



        }



    )



    bank_letter.letter_type = letter_type



    bank_letter.letter_date = letter_date



    bank_letter.bank_code = bank_code



    bank_letter.bank_name = bank_name



    if notes:



        bank_letter.notes = notes



    bank_letter.sender_name = actor_name



    bank_letter.sender_role = actor_role



    bank_letter.dossiers.add(*dossiers)



    bank_letter.save()







    success_msg = (



        f"نامه بانک دهک با شماره {letter_number} برای {updated_count} پرونده با موفقیت ثبت گردید."



        if letter_type == "decile"



        else f"نامه {bank_name} با شماره {letter_number} برای {updated_count} پرونده با موفقیت ثبت گردید و پرونده‌ها به مرحله ۷ ارجاع شدند."



    )



    return JsonResponse({



        "status": "success",



        "message": success_msg,



        "updated_count": updated_count,



        "updated_archives": updated_archives,



        "letter_type": letter_type,



        "letter_number": letter_number,



        "letter_date": letter_date,



        "bank_code": bank_code,



        "bank_name": bank_name,



        "letter_id": bank_letter.id



    })











def _build_bank_workbook(bank_code, bank_name, project_names, dossiers_qs, proj_meta=None):



    """



    Builds an openpyxl Workbook where each project assigned to this bank gets its own sheet.



    Exact 18-column standard format from official project unit sheet.



    """



    import openpyxl



    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side



    from openpyxl.utils import get_column_letter







    wb = openpyxl.Workbook()



    default_sheet = wb.active



    if default_sheet is not None:



        wb.remove(default_sheet)







    thin_border = Border(



        left=Side(style='thin', color='475569'),



        right=Side(style='thin', color='475569'),



        top=Side(style='thin', color='475569'),



        bottom=Side(style='thin', color='475569')



    )



    headers = [



        "ردیف", "نام", "نام خانوادگی", "رتبه", "کدملی", "شماره تماس",



        "کد بلوک", "طبقه", "شماره واحد", "متراژ پارکینگ مسقف", "شماره پارکینگ",



        "متراژ انباری", "شماره انباری", "تعداد خواب", "مشاعات", "متراژ مفید",



        "جهت", "جمع متراژ"



    ]



    col_widths = [8, 16, 18, 8, 14, 15, 12, 8, 10, 16, 14, 14, 14, 12, 12, 12, 12, 12]







    from collections import defaultdict



    dossiers_by_proj = defaultdict(list)



    for d in dossiers_qs.order_by("archive_number"):



        if d.project:



            dossiers_by_proj[d.project.strip()].append(d)







    sheet_names_used = set()



    for proj in project_names:



        clean_name = ''.join(c if c not in r':\\/?*[]\'"' else '-' for c in proj).strip()



        short_name = clean_name[:30] if len(clean_name) > 30 else clean_name



        if not short_name:



            short_name = "پروژه"



        base_name = short_name



        counter = 1



        while short_name in sheet_names_used:



            short_name = f"{base_name[:26]}_{counter}"



            counter += 1



        sheet_names_used.add(short_name)







        ws = wb.create_sheet(title=short_name)



        ws.views.sheetView[0].rightToLeft = True







        # Branch & Project Info



        meta = (proj_meta or {}).get(proj, {})



        branch_str = ""



        b_name = meta.get("branch_name")



        b_code = meta.get("branch_code")



        if b_name or b_code:



            parts = []



            if b_name: parts.append(f"شعبه {b_name}")



            if b_code: parts.append(f"کد {b_code}")



            branch_str = f" ({' - '.join(parts)})"







        # Title Banner (Row 1)



        ws.merge_cells("A1:R1")



        title_cell = ws["A1"]



        title_cell.value = f"فهرست معرفی متقاضیان پروژه {proj} - {bank_name}{branch_str}"



        title_cell.font = Font(name="Tahoma", size=11, bold=True, color="000000")



        title_cell.alignment = Alignment(horizontal="center", vertical="center")



        title_cell.fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")



        ws.row_dimensions[1].height = 34







        # Header Row (Row 2)



        for col_idx, h in enumerate(headers, 1):



            cell = ws.cell(row=2, column=col_idx, value=h)



            cell.font = Font(name="Tahoma", size=9, bold=True, color="000000")



            cell.fill = PatternFill(start_color="CBD5E1", end_color="CBD5E1", fill_type="solid")



            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)



            cell.border = thin_border



        ws.row_dimensions[2].height = 28







        # Project dossiers



        proj_dossiers = dossiers_by_proj.get(proj.strip(), [])



        row_idx = 3



        for idx, d in enumerate(proj_dossiers, 1):



            fn, ln = split_persian_name(d.full_name)



            row_vals = [



                idx,



                fn or d.full_name,



                ln,



                d.selection_rank or "",



                d.national_id or "",



                d.applicant_phone or "",



                d.block_code or d.block_name or "",



                d.floor_number or "",



                d.unit_number or d.unit_code or "",



                float(d.parking_area) if d.parking_area else "",



                d.parking_number or "",



                float(d.storage_area) if d.storage_area else "",



                d.storage_number or "",



                d.bedroom_count or "",



                float(d.common_area) if d.common_area else "",



                float(d.net_unit_area) if d.net_unit_area else "",



                d.unit_direction or ("شمالی" if is_villa_construction(d.site, d.construction_type) else ""),



                float(d.total_area) if d.total_area else "",



            ]



            for col_idx, val in enumerate(row_vals, 1):



                cell = ws.cell(row=row_idx, column=col_idx, value=val)



                cell.font = Font(name="Tahoma", size=9)



                cell.alignment = Alignment(horizontal="center", vertical="center")



                cell.border = thin_border



            ws.row_dimensions[row_idx].height = 22



            row_idx += 1







        for col_idx, w in enumerate(col_widths, 1):



            col_letter = get_column_letter(col_idx)



            ws.column_dimensions[col_letter].width = w







    if not wb.sheetnames:



        ws = wb.create_sheet(title=bank_name[:30])



        ws.views.sheetView[0].rightToLeft = True



        ws["A1"] = f"پروژه‌ای برای {bank_name} ثبت نگردیده است."







    return wb











@login_required(login_url='login')



def bank_letter_export_excel(request):



    """



    Exports Bank Introduction Letters:



    1) ?bank=melli / mellat / maskan / saderat / tejarat: Exports an Excel with a sheet for each project of that bank.



    2) ?bank=zip: Exports all 5 banks Excels packed in a single ZIP file.



    3) default: Single-sheet export for filtered archives or letter.



    """



    import io



    import urllib.parse



    import zipfile



    from django.http import HttpResponse







    bank_req = request.GET.get("bank", "").strip().lower()



    archive_str = request.GET.get("archives", "").strip()



    letter_number = request.GET.get("letter", "").strip()



    letter_type = request.GET.get("letter_type", "bank").strip().lower()



    if letter_number and letter_type != "decile":



        bl_type = BankLetter.objects.filter(letter_number=letter_number).values_list("letter_type", flat=True).first()



        if bl_type == "decile":



            letter_type = "decile"







    # Queryset



    if archive_str:



        arch_list = [int(a.strip()) for a in re.split(r'[\s,،]+', archive_str) if a.strip().isdigit()]



        dossiers_qs = HousingDossier.objects.filter(archive_number__in=arch_list)



    elif letter_number:



        if letter_type == "decile":



            dossiers_qs = HousingDossier.objects.filter(decile_bank_letter_number=letter_number)



        else:



            dossiers_qs = HousingDossier.objects.filter(bank_letter_number=letter_number)



    elif letter_type == "decile":



        dossiers_qs = HousingDossier.objects.filter(



            models.Q(current_stage__in=[16, 17, 18]) | models.Q(decile_loan_amount__gt=0) | models.Q(decile_bank_letter_number__gt="")



        )



    else:

        stage6_qs = HousingDossier.objects.filter(current_stage=6)

        dossiers_qs = stage6_qs







    # 1. Multi-bank ZIP Export: All 5 Banks Excels in one ZIP



    if bank_req == "zip":



        zip_buffer = io.BytesIO()



        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:



            for b_code, b_name in ProjectBankMapping.BANK_CHOICES:



                mapping_qs = ProjectBankMapping.objects.filter(bank_code=b_code).order_by("project_name")



                b_projs = [m.project_name for m in mapping_qs]



                proj_meta = {m.project_name: {"branch_name": m.branch_name, "branch_code": m.branch_code, "project_code": m.project_code} for m in mapping_qs}



                wb = _build_bank_workbook(b_code, b_name, b_projs, dossiers_qs, proj_meta=proj_meta)



                excel_buffer = io.BytesIO()



                wb.save(excel_buffer)



                excel_buffer.seek(0)



                file_name = f"Nameh_Bank_{b_name.replace(' ', '_')}_{len(b_projs)}_Projects.xlsx"



                zip_file.writestr(file_name, excel_buffer.getvalue())







        zip_buffer.seek(0)



        resp = HttpResponse(zip_buffer.getvalue(), content_type="application/zip")



        resp["Content-Disposition"] = 'attachment; filename="5_Banks_Project_Excel_Letters.zip"'



        return resp







    # 2. Specific Bank Export (e.g. maskan, melli, mellat, saderat, tejarat)



    valid_banks = dict(ProjectBankMapping.BANK_CHOICES)



    if bank_req in valid_banks:



        b_name = valid_banks[bank_req]



        mapping_qs = ProjectBankMapping.objects.filter(bank_code=bank_req).order_by("project_name")



        b_projs = [m.project_name for m in mapping_qs]



        proj_meta = {m.project_name: {"branch_name": m.branch_name, "branch_code": m.branch_code, "project_code": m.project_code} for m in mapping_qs}



        wb = _build_bank_workbook(bank_req, b_name, b_projs, dossiers_qs, proj_meta=proj_meta)



        excel_buffer = io.BytesIO()



        wb.save(excel_buffer)



        excel_buffer.seek(0)



        resp = HttpResponse(excel_buffer.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")



        enc_fname = urllib.parse.quote(f"Nameh_Bank_{b_name.replace(' ', '_')}.xlsx")



        resp["Content-Disposition"] = f"attachment; filename=\"{enc_fname}\"; filename*=UTF-8''{enc_fname}"



        return resp







    # 3. Default single-sheet export for filtered archives or project



    project_title = request.GET.get("project", "پروژه مسکونی")



    import openpyxl



    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side



    from openpyxl.utils import get_column_letter







    wb = openpyxl.Workbook()



    ws = wb.active



    sheet_tab_title = "نامه بانک دهک" if letter_type == "decile" else "نامه بانک"



    if ws is None:



        ws = wb.create_sheet(title=sheet_tab_title)



    else:



        ws.title = sheet_tab_title



    ws.views.sheetView[0].rightToLeft = True







    letter_date = request.GET.get("date", "").strip()



    if letter_type == "decile":



        sheet_title = f"معرفی‌نامه تسهیلات قرض‌الحسنه دهک‌های درآمدی پروژه {project_title}"



        if letter_number:



            sheet_title += f" (شماره نامه بانک دهک: {letter_number} مورخ {letter_date})"



        ws.merge_cells("A1:U1")



    else:



        sheet_title = f"محاسبه قیمت تمام شده انتخاب واحد پروژه {project_title}"



        if letter_number:



            sheet_title += f" (نامه رسمی بانک: {letter_number} مورخ {letter_date})"



        ws.merge_cells("A1:R1")



    title_cell = ws["A1"]



    title_cell.value = sheet_title



    title_cell.font = Font(name="Tahoma", size=13, bold=True, color="000000")



    title_cell.alignment = Alignment(horizontal="center", vertical="center")



    title_cell.fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")



    ws.row_dimensions[1].height = 36







    headers = [



        "ردیف", "نام", "نام خانوادگی", "رتبه", "کدملی", "شماره تماس",



        "کد بلوک", "طبقه", "شماره واحد", "متراژ پارکینگ مسقف", "شماره پارکینگ",



        "متراژ انباری", "شماره انباری", "تعداد خواب", "مشاعات", "متراژ مفید",



        "جهت", "جمع متراژ"



    ] + (["بانک عامل دهک", "مبلغ وام دهک (ریال)", "شماره نامه بانک دهک"] if letter_type == "decile" else [])



    thin_border = Border(



        left=Side(style='thin', color='475569'),



        right=Side(style='thin', color='475569'),



        top=Side(style='thin', color='475569'),



        bottom=Side(style='thin', color='475569')



    )



    for col_idx, h in enumerate(headers, 1):



        cell = ws.cell(row=2, column=col_idx, value=h)



        cell.font = Font(name="Tahoma", size=10, bold=True, color="000000")



        cell.fill = PatternFill(start_color="CBD5E1", end_color="CBD5E1", fill_type="solid")



        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)



        cell.border = thin_border



    ws.row_dimensions[2].height = 28







    row_idx = 3



    for idx, d in enumerate(dossiers_qs.order_by("archive_number"), 1):



        fn, ln = split_persian_name(d.full_name)



        row_vals = [



            idx,



            fn or d.full_name,



            ln,



            d.selection_rank or "",



            d.national_id or "",



            d.applicant_phone or "",



            d.block_code or d.block_name or "",



            d.floor_number or "",



            d.unit_number or d.unit_code or "",



            float(d.parking_area) if d.parking_area else "",



            d.parking_number or "",



            float(d.storage_area) if d.storage_area else "",



            d.storage_number or "",



            d.bedroom_count or "",



            float(d.common_area) if d.common_area else "",



            float(d.net_unit_area) if d.net_unit_area else "",



            d.unit_direction or ("شمالی" if is_villa_construction(d.site, d.construction_type) else ""),



            float(d.total_area) if d.total_area else "",



        ] + ([



            d.decile_loan_bank or "",



            int(d.decile_loan_amount) if d.decile_loan_amount else "",



            d.decile_bank_letter_number or "",



        ] if letter_type == "decile" else [])



        for col_idx, val in enumerate(row_vals, 1):



            cell = ws.cell(row=row_idx, column=col_idx, value=val)



            cell.font = Font(name="Tahoma", size=9)



            cell.alignment = Alignment(horizontal="center", vertical="center")



            cell.border = thin_border



        ws.row_dimensions[row_idx].height = 22



        row_idx += 1







    col_widths = [8, 16, 18, 8, 14, 15, 12, 8, 10, 16, 14, 14, 14, 12, 12, 12, 12, 12] + ([18, 18, 22] if letter_type == "decile" else [])



    for col_idx, w in enumerate(col_widths, 1):



        col_letter = get_column_letter(col_idx)



        ws.column_dimensions[col_letter].width = w







    output = io.BytesIO()



    wb.save(output)



    output.seek(0)



    resp = HttpResponse(output.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")



    dl_name = "Nameh_Bank_Dehak.xlsx" if letter_type == "decile" else "Nameh_Bank.xlsx"



    resp["Content-Disposition"] = f'attachment; filename="{dl_name}"'



    return resp











@login_required(login_url='login')



def export_notary_letter_word_view(request, pk):



    """Exports Notary Letter as a native Word .doc document."""



    from django.template.loader import render_to_string



    dossier = _get_dossier_by_pk(pk)



    html_content = render_to_string("dossiers/print_notary.html", {"dossier": dossier, "is_word_export": True}, request=request)



    response = HttpResponse(html_content, content_type="application/msword; charset=utf-8")



    response["Content-Disposition"] = f'attachment; filename="notary_letter_{dossier.archive_number or dossier.id}.doc"'



    return response











@login_required(login_url='login')



def export_dossier_summary_word_view(request, pk):



    """Exports 14-Signature Archival Dossier Summary as a native Word .doc document."""



    from django.template.loader import render_to_string



    dossier = _get_dossier_by_pk(pk)



    html = render_to_string("dossiers/print_summary.html",



                            _build_summary_context(request, dossier, is_word_export=True), request=request)



    resp = HttpResponse(html, content_type="application/msword; charset=utf-8")



    resp["Content-Disposition"] = f'attachment; filename="dossier_summary_{dossier.archive_number or dossier.id}.doc"'



    return resp



