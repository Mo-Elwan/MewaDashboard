#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build the Naama DXP Excel data template + shared workbook spec.

Safety: this script never executes index.html. It extracts only the named
top-level JS literal constants (balanced-bracket scan that skips strings and
comments) and evaluates those literals alone in Node.js with a tiny stub for
faField()/FA_* used by FILTER_APPLICABILITY. No page code, DOM, network or
secrets are touched.

Outputs (defaults):
  <workspace>/your_files/naama-dxp-data-template.xlsx
  database/workbook-spec.json
  database/excel-template-README.md

Regenerate:  python3 database/build_excel_template.py
Requires:    python3 + openpyxl, node (only to parse the JS literals).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

CONSTANTS = [
    "FILTER_OPTS", "SERVICES", "MONTHS", "NATIONALITIES", "DELEGATION_STATUSES",
    "DELEGATION_TYPES", "LICENSE_TYPES", "GEO_LOCATIONS", "LUCIDYA_INTERESTS",
    "SURVEYS", "UNDER_ANALYSIS", "INTEGRATIONS_DATA", "PLATFORM_PARAMS",
    "BEN_CATEGORIES", "RESIDENCY_ITEMS", "LICENSE_SECTORS", "CHANNELS_LIST",
    "REQUEST_STATUS_DEFS", "REQ_BY_BEN_GROUPS", "TECH_STACK_DATA",
    "DEFAULT_DATA_SOURCES", "FILTER_APPLICABILITY",
]

# ---------------------------------------------------------------- extraction
def extract_literal(html: str, name: str) -> str:
    """Return the JS literal assigned to `const|let NAME = ...` (balanced)."""
    m = re.search(r"\b(?:const|let)\s+" + re.escape(name) + r"\s*=\s*", html)
    if not m:
        raise ValueError(f"constant not found in index.html: {name}")
    i, start, depth, quote = m.end(), m.end(), 0, None
    while i < len(html):
        c, nxt = html[i], html[i + 1] if i + 1 < len(html) else ""
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c == "/" and nxt == "/":
            j = html.find("\n", i)
            i = len(html) if j < 0 else j
            continue
        elif c == "/" and nxt == "*":
            j = html.find("*/", i)
            if j < 0:
                raise ValueError(f"unterminated comment inside {name}")
            i = j + 2
            continue
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                return html[start:i + 1]
        i += 1
    raise ValueError(f"unbalanced literal for {name}")


def load_source_data(index_html: Path) -> dict:
    html = index_html.read_text(encoding="utf-8")
    prelude = (
        "const FILTER_DEFS=" + extract_literal(html, "FILTER_DEFS") + ";\n"
        "const FA_BEN=['benCat','residency','gender','special','age'];\n"
        "const FA_SVC=['svcCat','mainClass','subClass'];\n"
        "const FA_ALL=FILTER_DEFS.map(f=>f.key);\n"
        "const faField=(ar,en,applies,conditional,noteAr,noteEn)=>"
        "({ar,en,applies:applies||[],conditional:conditional||[],"
        "noteAr:noteAr||'',noteEn:noteEn||''});\n"
    )
    code = prelude + "\n".join(
        f"const {n}={extract_literal(html, n)};" for n in CONSTANTS
    ) + "\nconsole.log(JSON.stringify({" + ",".join(CONSTANTS + ["FILTER_DEFS"]) + "}));"
    proc = subprocess.run(["node", "-e", code], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"node failed to parse extracted literals:\n{proc.stderr[:2000]}")
    return json.loads(proc.stdout)


def slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return s or fallback


def blank(v):
    return None if v in ("", None) else v


# ------------------------------------------------------------------- schema
# Column tuple: key, arabic label, type, required, allowed, relation, description, width
def C(key, label, typ="string", req=False, allowed=None, relation=None, desc="", width=18):
    return {"key": key, "label_ar": label, "type": typ, "required": req,
            "allowed": allowed, "relation": relation, "description_ar": desc, "width": width}


BOOL = C("is_example", "مثال حالي قابل للاستبدال؟", "boolean", True, [True, False], None,
         "TRUE = صف مثال منقول من اللوحة الحالية ويجب استبداله بالبيانات الفعلية قبل الربط؛ FALSE = بيانات فعلية.", 14)
HIDDEN = C("is_hidden", "مخفي؟", "boolean", False, [True, False], None,
           "TRUE لإخفاء العنصر من العرض دون حذفه.", 11)
SORT = C("sort_order", "ترتيب العرض", "integer", False, None, None,
         "ترتيب تصاعدي داخل المجموعة (يبدأ من 1).", 12)
COLOR = C("color", "اللون (HEX)", "color_hex", False, None, None,
          "لون العرض بصيغة #RRGGBB.", 13)
NAME_AR = C("name_ar", "الاسم بالعربية", "string", True, None, None, "الاسم المعروض بالعربية.", 34)
NAME_EN = C("name_en", "الاسم بالإنجليزية", "string", False, None, None, "الاسم المعروض بالإنجليزية.", 34)

SVC_CATS = ["agriculture", "water", "livestock", "environment", "fisheries"]
MAIN_CLASSES = ["licenses", "permits", "registries", "support"]
SUB_CLASSES = ["preliminary", "construction", "operational", "wells", "import",
               "export", "clearances", "breeders", "apiaries", "labor"]


def count_col(key, label, desc="", req=False):
    return C(key, label, "integer", req, None, None, desc or "عدد صحيح غير سالب.", 16)


SCHEMA = [
    {"name": "تعليمات", "key": "instructions", "tab": "14573A", "freeze": "A3",
     "purpose_ar": "شرح كيفية تعبئة القالب وقواعد الربط. ورقة مرجعية محمية بالكامل.",
     "purpose_en": "How to fill the template and the linking rules. Fully protected reference sheet.",
     "source_constants": [], "primary_key": ["section_key"], "protected_all": True,
     "columns": [
         C("section_key", "مفتاح القسم", "string", True, None, None, "معرّف ثابت لقسم التعليمات.", 22),
         C("title_ar", "العنوان", "string", True, None, None, "عنوان قسم التعليمات.", 34),
         C("body_ar", "الشرح بالعربية", "string", True, None, None, "نص التعليمات بالعربية.", 110),
         C("body_en", "الشرح بالإنجليزية", "string", False, None, None, "نفس التعليمات بالإنجليزية.", 80),
     ]},
    {"name": "قاموس_البيانات", "key": "data_dictionary", "tab": "14573A", "freeze": "C3",
     "purpose_ar": "قاموس مولّد آليًا من workbook-spec.json: كل ورقة وعمود ونوعه وعلاقاته.",
     "purpose_en": "Auto-generated dictionary from workbook-spec.json: every sheet/column, type and relation.",
     "source_constants": [], "primary_key": ["sheet_name", "column_key"], "protected_all": True,
     "columns": [
         C("sheet_name", "اسم الورقة", "string", True, None, None, "اسم الورقة كما يظهر في المصنف.", 20),
         C("column_key", "مفتاح العمود", "string", True, None, None, "المفتاح الثابت في الصف الأول.", 30),
         C("label_ar", "العنوان العربي", "string", True, None, None, "العنوان العربي في الصف الثاني.", 30),
         C("data_type", "نوع البيانات", "string", True, None, None, "نوع القيمة المتوقع.", 16),
         C("required", "إلزامي؟", "boolean", True, [True, False], None, "هل العمود إلزامي لكل صف بيانات؟", 11),
         C("allowed_values", "القيم المسموحة", "string", False, None, None, "قائمة القيم المسموحة إن وجدت.", 42),
         C("relation", "العلاقة", "string", False, None, None, "علاقة العمود بأوراق/مفاتيح أخرى.", 42),
         C("description_ar", "الوصف", "string", False, None, None, "وصف العمود وقاعدة تعبئته.", 64),
         BOOL,
     ]},
    {"name": "مؤشرات_المنصة", "key": "platform_params", "tab": "1B8354", "freeze": "B3",
     "purpose_ar": "معاملات المنصة العامة (PLATFORM_PARAMS): صف لكل معامل.",
     "purpose_en": "Platform-wide parameters (PLATFORM_PARAMS): one row per parameter.",
     "source_constants": ["PLATFORM_PARAMS"], "primary_key": ["param_key"],
     "columns": [
         C("param_key", "مفتاح المؤشر/المعامل", "string", True, None, None,
           "المفتاح الثابت كما في PLATFORM_PARAMS؛ لا تغيّره.", 30),
         C("value", "القيمة", "mixed", True, None, None,
           "القيمة: رقم أو تاريخ أو نص حسب value_type.", 20),
         C("value_type", "نوع القيمة", "enum", True, ["integer", "decimal", "date", "text"], None,
           "نوع قيمة هذا الصف.", 14),
         C("unit", "الوحدة", "string", False, None, None, "وحدة القياس (عدد، %، ثانية، يوم...).", 14),
         C("description_ar", "الوصف بالعربية", "string", False, None, None, "معنى المعامل وأثره.", 58),
         C("description_en", "الوصف بالإنجليزية", "string", False, None, None, "معنى المعامل بالإنجليزية.", 58),
         BOOL,
     ]},
    {"name": "الخدمات", "key": "services", "tab": "1B8354", "freeze": "C3",
     "purpose_ar": "صف لكل خدمة بكل قيمها العددية والنصية وأسباب الإرجاع/الرفض والحقل المسبب والشكوى وملخص رحلتي هوت جار (الخطوات التفصيلية في خطوات_هوت_جار).",
     "purpose_en": "One row per service with all numeric/text values, return/rejection reasons, problem field, complaint cause and both Hotjar journey summaries (step detail in خطوات_هوت_جار).",
     "source_constants": ["SERVICES"], "primary_key": ["service_id"],
     "columns": [
         C("service_id", "معرّف الخدمة", "string", True, None,
           "يُربط بـ service_id في خطوات_هوت_جار", "معرّف ثابت فريد للخدمة (snake_case).", 20),
         NAME_AR, NAME_EN,
         C("service_category", "فئة الخدمة", "enum", True, SVC_CATS,
           "قيمة من خيارات_الفلاتر حيث filter_id=svcCat", "فئة الخدمة القطاعية.", 17),
         C("main_class", "التصنيف الرئيسي", "enum", True, MAIN_CLASSES,
           "قيمة من خيارات_الفلاتر حيث filter_id=mainClass", "التصنيف الرئيسي للخدمة.", 17),
         C("sub_class", "التصنيف الفرعي", "enum", True, SUB_CLASSES,
           "قيمة من خيارات_الفلاتر حيث filter_id=subClass وparent_option_id=main_class", "التصنيف الفرعي للخدمة.", 17),
         count_col("requests", "إجمالي الطلبات", req=True),
         count_col("completed", "طلبات مكتملة"),
         count_col("in_progress", "طلبات قيد المعالجة"),
         count_col("returned", "طلبات مرجعة"),
         count_col("rejected", "طلبات مرفوضة"),
         count_col("draft", "طلبات مسودة"),
         count_col("visits", "الزيارات"),
         count_col("requesting_beneficiaries", "المستفيدون الذين طلبوا"),
         count_col("visiting_beneficiaries", "المستفيدون الذين زاروا"),
         C("bounce_rate_pct", "نسبة الارتداد (%)", "percent_points", False, None, None,
           "نسبة مئوية بنقاط مئوية من 0 إلى 100 (مثال: 18.4 تعني 18.4%).", 16),
         count_col("favorites", "التفضيلات"),
         count_col("searches", "عمليات البحث"),
         C("avg_completion_sec", "متوسط زمن الإنجاز (ثانية)", "decimal", False, None, None,
           "متوسط زمن إنجاز الطلب بالثواني.", 18),
         C("total_hours", "إجمالي الساعات", "decimal", False, None, None,
           "إجمالي ساعات الإنجاز.", 15),
         C("speed_group", "مجموعة السرعة", "enum", False, ["fast", "slow"], None,
           "تصنيف سرعة الخدمة.", 14),
         C("rating", "التقييم (من 5)", "rating", False, None, None,
           "متوسط تقييم الخدمة من 0 إلى 5.", 14),
         count_col("complaints", "عدد الشكاوى"),
         count_col("lucidya_positive", "لوسيديا: منشورات إيجابية"),
         count_col("lucidya_negative", "لوسيديا: منشورات سلبية"),
         count_col("lucidya_interactions", "لوسيديا: التفاعلات"),
         C("return_reason_ar", "أهم سبب إرجاع (عربي)", "string", False, None, None, "أهم سبب لإرجاع الطلبات.", 40),
         C("return_reason_en", "أهم سبب إرجاع (إنجليزي)", "string", False, None, None, "أهم سبب إرجاع بالإنجليزية.", 40),
         count_col("return_reason_count", "تكرار سبب الإرجاع"),
         C("rejection_reason_ar", "أهم سبب رفض (عربي)", "string", False, None, None,
           "أهم سبب لرفض الطلبات. فارغ في الأمثلة: المصدر الحالي لا يخزّنه صراحة ويولّد بديلًا وقت التشغيل.", 40),
         C("rejection_reason_en", "أهم سبب رفض (إنجليزي)", "string", False, None, None, "أهم سبب رفض بالإنجليزية.", 40),
         count_col("rejection_reason_count", "تكرار سبب الرفض"),
         C("problem_field_ar", "الحقل/المتطلب المسبب (عربي)", "string", False, None, None,
           "الحقل أو المتطلب الأكثر تسببًا في الإرجاع/الرفض.", 40),
         C("problem_field_en", "الحقل/المتطلب المسبب (إنجليزي)", "string", False, None, None, "الحقل المسبب بالإنجليزية.", 40),
         count_col("problem_field_custom_count", "تكرار الحقل المسبب (يدوي)",
                   "عدد يدوي اختياري؛ إن تُرك فارغًا يُحسب من تكراري الإرجاع والرفض."),
         C("complaint_cause_ar", "أهم مسبب شكاوى (عربي)", "string", False, None, None, "أهم مسبب لشكاوى الخدمة.", 40),
         C("complaint_cause_en", "أهم مسبب شكاوى (إنجليزي)", "string", False, None, None, "مسبب الشكاوى بالإنجليزية.", 40),
         C("hotjar_completed_total_text_ar", "هوت جار مكتمل: الزمن الكلي (نص عربي)", "string", False, None, None,
           "نص الزمن الكلي لرحلة الإكمال كما يُعرض.", 22),
         C("hotjar_completed_total_text_en", "هوت جار مكتمل: الزمن الكلي (نص إنجليزي)", "string", False, None, None, "نص الزمن الكلي بالإنجليزية.", 22),
         count_col("hotjar_completed_beneficiaries", "هوت جار مكتمل: المستفيدون"),
         count_col("hotjar_completed_completed_count", "هوت جار مكتمل: عدد المكتمل"),
         count_col("hotjar_completed_usage_count", "هوت جار مكتمل: عدد الاستخدام"),
         count_col("hotjar_completed_requests_count", "هوت جار مكتمل: عدد الطلبات"),
         C("hotjar_incomplete_total_text_ar", "هوت جار غير مكتمل: الزمن الكلي (نص عربي)", "string", False, None, None,
           "نص الزمن الكلي لرحلة عدم الإكمال كما يُعرض.", 22),
         C("hotjar_incomplete_total_text_en", "هوت جار غير مكتمل: الزمن الكلي (نص إنجليزي)", "string", False, None, None, "نص الزمن الكلي بالإنجليزية.", 22),
         C("hotjar_incomplete_challenge_step_ar", "هوت جار غير مكتمل: خطوة التحدي (عربي)", "string", False, None, None,
           "الخطوة الأصعب في رحلة عدم الإكمال.", 30),
         C("hotjar_incomplete_challenge_step_en", "هوت جار غير مكتمل: خطوة التحدي (إنجليزي)", "string", False, None, None, "خطوة التحدي بالإنجليزية.", 30),
         C("hotjar_incomplete_dropoff_point_ar", "هوت جار غير مكتمل: نقطة التوقف (عربي)", "string", False, None, None,
           "نقطة توقف/انسحاب المستفيدين.", 30),
         C("hotjar_incomplete_dropoff_point_en", "هوت جار غير مكتمل: نقطة التوقف (إنجليزي)", "string", False, None, None, "نقطة التوقف بالإنجليزية.", 30),
         count_col("hotjar_incomplete_beneficiaries", "هوت جار غير مكتمل: المستفيدون"),
         count_col("hotjar_incomplete_incomplete_count", "هوت جار غير مكتمل: عدد غير المكتمل"),
         count_col("hotjar_incomplete_usage_count", "هوت جار غير مكتمل: عدد الاستخدام"),
         count_col("hotjar_incomplete_requests_count", "هوت جار غير مكتمل: عدد الطلبات"),
         HIDDEN, BOOL,
     ]},
    {"name": "خطوات_هوت_جار", "key": "hotjar_steps", "tab": "35936B", "freeze": "D3",
     "purpose_ar": "صف لكل خطوة في رحلتي هوت جار (المكتملة/غير المكتملة) لكل خدمة.",
     "purpose_en": "One row per Hotjar journey step (completed/incomplete) per service.",
     "source_constants": ["SERVICES[].hotjarCompleted.steps", "SERVICES[].hotjarIncomplete.steps"],
     "primary_key": ["service_id", "path_type", "step_order"],
     "columns": [
         C("service_id", "معرّف الخدمة", "string", True, None,
           "يرجع إلى الخدمات.service_id", "معرّف الخدمة صاحبة الرحلة.", 20),
         C("path_type", "نوع الرحلة", "enum", True, ["completed", "incomplete"], None,
           "completed = رحلة مكتملة، incomplete = رحلة غير مكتملة.", 16),
         C("step_order", "ترتيب الخطوة", "integer", True, None, None,
           "ترتيب الخطوة داخل الرحلة بدءًا من 1.", 13),
         C("step_name_ar", "اسم الخطوة بالعربية", "string", True, None, None, "اسم الخطوة كما يُعرض.", 36),
         C("step_name_en", "اسم الخطوة بالإنجليزية", "string", False, None, None, "اسم الخطوة بالإنجليزية.", 36),
         C("step_seconds", "زمن الخطوة (ثانية)", "decimal", False, None, None,
           "متوسط زمن الخطوة بالثواني.", 16),
         C("is_challenge", "خطوة تحدي؟", "boolean", False, [True, False], None,
           "TRUE إذا كانت الخطوة هي نقطة التحدي/التعثر.", 13),
         BOOL,
     ]},
    {"name": "توزيعات", "key": "distributions", "tab": "35936B", "freeze": "C3",
     "purpose_ar": "كل التوزيعات العامة في جدول واحد مميّز بـ dataset_key (جنسيات، تفويضات، تراخيص، فئات مستفيدين، إقامة، قنوات، حالات طلب، شرائح طلبات، اهتمامات لوسيديا، قطاعات تراخيص).",
     "purpose_en": "All generic distributions in one table keyed by dataset_key (nationalities, delegations, licenses, beneficiary categories, residency, channels, request statuses, request segments, Lucidya interests, license sectors).",
     "source_constants": ["NATIONALITIES", "DELEGATION_STATUSES", "DELEGATION_TYPES", "LICENSE_TYPES",
                          "LUCIDYA_INTERESTS", "BEN_CATEGORIES", "RESIDENCY_ITEMS", "LICENSE_SECTORS",
                          "CHANNELS_LIST", "REQUEST_STATUS_DEFS", "REQ_BY_BEN_GROUPS"],
     "primary_key": ["dataset_key", "item_id"],
     "columns": [
         C("dataset_key", "مفتاح مجموعة البيانات", "enum", True,
           ["nationalities", "delegation_statuses", "delegation_types", "license_types",
            "lucidya_interests", "ben_categories", "residency_items", "license_sectors",
            "channels", "request_status_defs", "req_by_ben_groups"], None,
           "المجموعة التي ينتمي لها الصف.", 24),
         C("item_id", "معرّف العنصر", "string", True, None, None,
           "معرّف ثابت للعنصر داخل مجموعته.", 22),
         NAME_AR, NAME_EN,
         C("value_type", "نوع القيمة", "enum", True,
           ["fraction", "percent_points", "count", "definition"], None,
           "fraction = كسر 0..1، percent_points = نسبة 0..100، count = عدد، definition = تعريف بلا قيمة رقمية.", 17),
         C("value", "القيمة", "decimal", False, None, None,
           "القيمة وفق value_type؛ فارغة لصفوف definition.", 15),
         COLOR, SORT, HIDDEN,
         count_col("custom_count", "عدد يدوي بديل",
                   "عدد يدوي اختياري يحل محل القيمة المحسوبة من النسبة (لشرائح الطلبات)."),
         C("custom_top_service_ar", "أعلى خدمة يدويًا (عربي)", "string", False, None, None,
           "اسم أعلى خدمة لهذه الشريحة إن أُدخل يدويًا.", 30),
         C("custom_top_service_en", "أعلى خدمة يدويًا (إنجليزي)", "string", False, None, None, "أعلى خدمة بالإنجليزية.", 30),
         count_col("custom_top_count", "عدد أعلى خدمة يدويًا"),
         C("filter_name_ar", "اسم الفلتر بالعربية", "string", False, None,
           "يطابق خيارات_الفلاتر.name_ar عند الربط", "الاسم المستخدم في قائمة الفلتر إن اختلف عن اسم العرض (القنوات).", 24),
         C("filter_name_en", "اسم الفلتر بالإنجليزية", "string", False, None, None, "اسم الفلتر بالإنجليزية.", 24),
         C("background_color", "لون الخلفية (HEX)", "color_hex", False, None, None,
           "لون خلفية البطاقة بصيغة #RRGGBB (بطاقات الإقامة).", 16),
         C("service_category", "فئة الخدمة المرتبطة", "enum", False, SVC_CATS,
           "قيمة من خيارات_الفلاتر حيث filter_id=svcCat", "فئة الخدمة المرتبطة بالعنصر (قطاعات التراخيص).", 17),
         BOOL,
     ]},
    {"name": "جغرافيا", "key": "geo", "tab": "35936B", "freeze": "B3",
     "purpose_ar": "زيارات هوت جار حسب الدولة والمدينة (GEO_LOCATIONS).",
     "purpose_en": "Hotjar visits by country and city (GEO_LOCATIONS).",
     "source_constants": ["GEO_LOCATIONS"], "primary_key": ["country_en", "city_en"],
     "columns": [
         C("country_ar", "الدولة بالعربية", "string", True, None, None, "اسم الدولة بالعربية.", 24),
         C("country_en", "الدولة بالإنجليزية", "string", True, None, None, "اسم الدولة بالإنجليزية.", 24),
         C("city_ar", "المدينة بالعربية", "string", True, None, None, "اسم المدينة/المنطقة بالعربية.", 26),
         C("city_en", "المدينة بالإنجليزية", "string", True, None, None, "اسم المدينة بالإنجليزية.", 26),
         C("pct_fraction", "حصة الزيارات (كسر 0..1)", "fraction", True, None, None,
           "حصة الموقع من الزيارات ككسر بين 0 و1 (0.34 = 34%).", 20),
         count_col("custom_visits", "زيارات يدوية بديلة",
                   "عدد زيارات يدوي اختياري يحل محل المحسوب من الحصة."),
         count_col("custom_beneficiaries", "مستفيدون يدويًا",
                   "عدد مستفيدين يدوي اختياري يحل محل المحسوب من الحصة."),
         SORT, HIDDEN, BOOL,
     ]},
    {"name": "تقنيات", "key": "tech_stack", "tab": "35936B", "freeze": "C3",
     "purpose_ar": "الأجهزة وأنظمة التشغيل والمتصفحات ونسبها لكل قناة (TECH_STACK_DATA).",
     "purpose_en": "Devices, operating systems and browsers with per-channel shares (TECH_STACK_DATA).",
     "source_constants": ["TECH_STACK_DATA"], "primary_key": ["category", "item_id"],
     "columns": [
         C("category", "الفئة التقنية", "enum", True, ["devices", "os", "browsers"], None,
           "devices = أجهزة، os = أنظمة تشغيل، browsers = متصفحات.", 16),
         C("item_id", "معرّف العنصر", "string", True, None, None, "معرّف ثابت داخل الفئة.", 20),
         NAME_AR, NAME_EN, COLOR,
         C("all_pct", "النسبة إجمالًا (%)", "percent_points", False, None, None, "نسبة مئوية 0..100 لكل القنوات.", 16),
         C("portal_pct", "منصة نما (%)", "percent_points", False, None, None, "نسبة مئوية 0..100 لقناة منصة نما.", 16),
         C("app_pct", "تطبيق نما (%)", "percent_points", False, None, None, "نسبة مئوية 0..100 لقناة تطبيق نما.", 16),
         C("tawakkalna_pct", "توكلنا (%)", "percent_points", False, None, None, "نسبة مئوية 0..100 لقناة توكلنا.", 16),
         SORT, HIDDEN, BOOL,
     ]},
    {"name": "استبيانات", "key": "surveys", "tab": "A67C1A", "freeze": "B3",
     "purpose_ar": "الاستبيانات وحالتها وعدد تفاعلاتها (SURVEYS).",
     "purpose_en": "Surveys, their status and interaction counts (SURVEYS).",
     "source_constants": ["SURVEYS"], "primary_key": ["survey_id"],
     "columns": [
         C("survey_id", "معرّف الاستبيان", "string", True, None, None, "معرّف ثابت للاستبيان.", 22),
         NAME_AR, NAME_EN,
         count_col("interactions", "عدد التفاعلات", req=True),
         C("status_ar", "الحالة بالعربية", "string", False, None, None, "حالة الاستبيان كما تُعرض بالعربية.", 18),
         C("status_en", "الحالة بالإنجليزية", "string", False, None, None, "حالة الاستبيان بالإنجليزية.", 18),
         SORT, HIDDEN, BOOL,
     ]},
    {"name": "تحت_التحليل", "key": "under_analysis", "tab": "A67C1A", "freeze": "B3",
     "purpose_ar": "الخدمات تحت التحليل ومراحلها ونسب تقدمها (UNDER_ANALYSIS).",
     "purpose_en": "Services under analysis, stages and progress (UNDER_ANALYSIS).",
     "source_constants": ["UNDER_ANALYSIS"], "primary_key": ["item_id"],
     "columns": [
         C("item_id", "معرّف العنصر", "string", True, None, None, "معرّف ثابت للخدمة تحت التحليل.", 24),
         C("service_category", "فئة الخدمة", "enum", True, SVC_CATS,
           "قيمة من خيارات_الفلاتر حيث filter_id=svcCat", "فئة الخدمة القطاعية.", 17),
         NAME_AR, NAME_EN,
         C("stage_ar", "مرحلة التحليل بالعربية", "string", False, None, None, "مرحلة التحليل الحالية.", 30),
         C("stage_en", "مرحلة التحليل بالإنجليزية", "string", False, None, None, "مرحلة التحليل بالإنجليزية.", 30),
         C("progress_pct", "نسبة التقدم (%)", "percent_points", False, None, None, "نسبة تقدم التحليل 0..100.", 16),
         SORT, HIDDEN, BOOL,
     ]},
    {"name": "تكاملات", "key": "integrations", "tab": "A67C1A", "freeze": "C3",
     "purpose_ar": "حصر التكاملات: جهات خارجية وأنظمة داخلية وأدوات DXP (INTEGRATIONS_DATA).",
     "purpose_en": "Integration inventory: external entities, internal systems and DXP tools (INTEGRATIONS_DATA).",
     "source_constants": ["INTEGRATIONS_DATA"], "primary_key": ["group_key", "item_id"],
     "columns": [
         C("group_key", "مجموعة التكامل", "enum", True, ["external", "internal", "tools"], None,
           "external = جهات خارجية، internal = أنظمة داخلية، tools = أدوات DXP.", 16),
         C("item_id", "معرّف العنصر", "string", True, None, None, "معرّف ثابت داخل المجموعة.", 26),
         NAME_AR, NAME_EN,
         C("domain_ar", "نطاق البيانات بالعربية", "string", False, None, None, "ما يوفره التكامل من بيانات.", 44),
         C("domain_en", "نطاق البيانات بالإنجليزية", "string", False, None, None, "نطاق البيانات بالإنجليزية.", 44),
         C("status", "حالة التكامل", "enum", True,
           ["candidate", "planned", "active", "inactive", "deprecated"], None,
           "candidate = مرشح، planned = مخطط، active = مفعّل، inactive = غير مفعّل، deprecated = مهجور.", 16),
         C("sync_method", "طريقة المزامنة", "string", False, None, None,
           "طريقة/وتيرة المزامنة (Real-time API، CDC Streaming...).", 22),
         SORT, HIDDEN, BOOL,
     ]},
    {"name": "خيارات_الفلاتر", "key": "filter_options", "tab": "2B7AA3", "freeze": "C3",
     "purpose_ar": "خيارات كل فلتر وأوزانها وعلاقة الأب (FILTER_OPTS). فلتر الفترة الزمنية date لا خيارات له.",
     "purpose_en": "Options of every filter with weights and parent relation (FILTER_OPTS). The date filter has no options.",
     "source_constants": ["FILTER_OPTS"], "primary_key": ["filter_id", "option_id"],
     "columns": [
         C("filter_id", "معرّف الفلتر", "enum", True,
           ["benCat", "residency", "gender", "special", "ageGroup", "svcCat",
            "mainClass", "subClass", "status", "channel"], None,
           "الفلتر الذي تنتمي له الخيار. ملاحظة: توافق_الفلاتر يستخدم age مقابل ageGroup هنا.", 17),
         C("option_id", "معرّف الخيار", "string", True, None, None,
           "معرّف ثابت للخيار داخل فلتره؛ all = الكل.", 20),
         C("parent_option_id", "معرّف الخيار الأب", "string", False, None,
           "يرجع إلى option_id داخل filter_id=mainClass (للتصنيف الفرعي)",
           "الخيار الأب للخيارات المتفرعة (التصنيف الفرعي تحت الرئيسي).", 20),
         NAME_AR, NAME_EN,
         C("weight", "الوزن (كسر 0..1)", "fraction", False, None, None,
           "وزن الخيار النسبي المستخدم في إعادة حساب المؤشرات عند التصفية؛ فارغ إن لا وزن.", 16),
         SORT, HIDDEN, BOOL,
     ]},
    {"name": "توافق_الفلاتر", "key": "filter_applicability", "tab": "2B7AA3", "freeze": "D3",
     "purpose_ar": "مدى انطباق كل فلتر على كل حقل/مؤشر (FILTER_APPLICABILITY): صف لكل حقل×فلتر.",
     "purpose_en": "Applicability of each filter to each field/KPI (FILTER_APPLICABILITY): one row per field x filter.",
     "source_constants": ["FILTER_APPLICABILITY", "FILTER_DEFS"], "primary_key": ["field_id", "filter_id"],
     "columns": [
         C("field_id", "معرّف الحقل/المؤشر", "string", True, None, None,
           "معرّف ثابت للحقل أو المؤشر أو البطاقة.", 30),
         C("field_name_ar", "اسم الحقل بالعربية", "string", False, None, None, "اسم الحقل كما يُعرض.", 40),
         C("field_name_en", "اسم الحقل بالإنجليزية", "string", False, None, None, "اسم الحقل بالإنجليزية.", 40),
         C("filter_id", "معرّف الفلتر", "enum", True,
           ["date", "benCat", "residency", "gender", "special", "age",
            "svcCat", "mainClass", "subClass", "status", "channel"], None,
           "الفلتر محل التقييم. ملاحظة: age هنا يقابل ageGroup في خيارات_الفلاتر.", 16),
         C("mode", "مدى الانطباق", "enum", True, ["applies", "conditional", "not"], None,
           "applies = ينطبق، conditional = مشروط بتعريف/ربط من المصدر، not = لا ينطبق.", 16),
         C("note_ar", "ملاحظة التعريف بالعربية", "string", False, None, None,
           "شرح قيد الانطباق أو التعريف المطلوب من المصدر.", 70),
         C("note_en", "ملاحظة التعريف بالإنجليزية", "string", False, None, None, "ملاحظة التعريف بالإنجليزية.", 70),
         C("source_ids", "معرّفات المصادر", "string", False, None,
           "قائمة مفصولة بفواصل من مصادر_البيانات.source_id",
           "مصادر بيانات هذا الحقل؛ فارغة في الأمثلة لأن المصدر الحالي لا يربطها صراحة.", 30),
         BOOL,
     ]},
    {"name": "مصادر_البيانات", "key": "data_sources", "tab": "2B7AA3", "freeze": "B3",
     "purpose_ar": "كتالوج مصادر البيانات (DEFAULT_DATA_SOURCES).",
     "purpose_en": "Data source catalog (DEFAULT_DATA_SOURCES).",
     "source_constants": ["DEFAULT_DATA_SOURCES"], "primary_key": ["source_id"],
     "columns": [
         C("source_id", "معرّف المصدر", "string", True, None,
           "يُستخدم في توافق_الفلاتر.source_ids", "معرّف ثابت لمصدر البيانات.", 20),
         NAME_AR, NAME_EN,
         C("is_builtin", "مصدر مدمج؟", "boolean", False, [True, False], None,
           "TRUE للمصادر المدمجة أصلًا في اللوحة.", 13),
         HIDDEN, BOOL,
     ]},
    {"name": "أشهر_الاتجاه", "key": "trend_months", "tab": "2B7AA3", "freeze": "B3",
     "purpose_ar": "أشهر الاتجاه الزمني ومعامل كل شهر (MONTHS).",
     "purpose_en": "Trend months and each month's factor (MONTHS).",
     "source_constants": ["MONTHS"], "primary_key": ["month_key"],
     "columns": [
         C("month_key", "مفتاح الشهر (YYYY-MM)", "string", True, None, None,
           "الشهر بصيغة YYYY-MM مثل 2026-01.", 20),
         C("month_start_date", "تاريخ بداية الشهر", "date", False, None, None,
           "أول يوم في الشهر كتاريخ فعلي.", 18),
         NAME_AR, NAME_EN,
         C("factor", "معامل الشهر", "factor", True, None, None,
           "معامل ترجيح الشهر في الاتجاه الزمني (1 = متوسط).", 14),
         SORT, BOOL,
     ]},
]

# ------------------------------------------------------------- row builders
PARAM_META = {  # key -> (unit_ar, description_ar, description_en)
    "baseTotalServices": ("خدمة", "إجمالي عدد خدمات نما الأساسي.", "Base total Naama services."),
    "baseRegisteredBen": ("مستفيد", "إجمالي المستفيدين المسجلين الأساسي.", "Base registered beneficiaries."),
    "baseDelegations": ("تفويض", "إجمالي التفويضات الأساسي.", "Base total delegations."),
    "visitorMultiplier": ("معامل", "معامل تقدير الزوار من المستفيدين الزائرين.", "Visitor estimation multiplier."),
    "seniorsSharePct": ("%", "نسبة كبار السن من المستفيدين.", "Seniors share of beneficiaries."),
    "seniorsWaqarPct": ("%", "نسبة حاملي بطاقة وقار من كبار السن.", "Waqar holders among seniors."),
    "pwdSharePct": ("%", "نسبة ذوي الاحتياجات الخاصة من المستفيدين.", "PwD share of beneficiaries."),
    "pwdWaqarPct": ("%", "نسبة حاملي بطاقة وقار من ذوي الاحتياجات الخاصة.", "Waqar holders among PwD."),
    "malePct": ("%", "نسبة الذكور من المستفيدين.", "Male share of beneficiaries."),
    "fastThresholdSec": ("ثانية", "حد اعتبار الخدمة سريعة الإنجاز.", "Fast-service completion threshold."),
    "defaultDateFrom": ("تاريخ", "تاريخ بداية الفترة الافتراضية.", "Default period start date."),
    "defaultDateTo": ("تاريخ", "تاريخ نهاية الفترة الافتراضية.", "Default period end date."),
    "dateMin": ("تاريخ", "أدنى تاريخ مسموح في فلتر الفترة.", "Minimum selectable date."),
    "dateMax": ("تاريخ", "أقصى تاريخ مسموح في فلتر الفترة.", "Maximum selectable date."),
    "dateScaleBaseDays": ("يوم", "عدد أيام الفترة المرجعية لمعايرة الحجم بالفترة.", "Reference period days for date scaling."),
    "maxDateDays": ("يوم", "أقصى طول مسموح للفترة المختارة.", "Maximum selectable period length."),
    "rejectionFallbackPct": ("%", "نسبة بديلة لتقدير تكرار سبب الرفض عند غيابه.", "Fallback % for rejection-reason count."),
    "returnFallbackPct": ("%", "نسبة بديلة لتقدير تكرار سبب الإرجاع عند غيابه.", "Fallback % for return-reason count."),
    "reqBenBasePct": ("%", "نسبة أساسية في معايرة المستفيدين الطالبين.", "Base % in requesting-beneficiaries scaling."),
    "registeredSampleBasePct": ("%", "نسبة أساسية في معايرة المسجلين حسب الخدمات المختارة.", "Base % in registered scaling by selected services."),
    "delegationSampleBasePct": ("%", "نسبة أساسية في معايرة التفويضات حسب الخدمات المختارة.", "Base % in delegation scaling by selected services."),
    "bounceWarningPct": ("%", "حد التحذير لنسبة الارتداد.", "Bounce-rate warning threshold."),
    "ratingMax": ("نجمة", "الحد الأقصى لمقياس التقييم.", "Rating scale maximum."),
    "trendShortDays": ("يوم", "حد الفترة القصيرة لعرض الاتجاه أسبوعيًا.", "Short-period threshold for weekly trend buckets."),
    "trendBuckets": ("فترة", "عدد فترات الاتجاه للفترات القصيرة.", "Trend bucket count for short periods."),
    "trendAxisHeadroomPct": ("%", "هامش أعلى محور الاتجاه كنسبة من القيمة القصوى.", "Trend axis headroom % above max."),
    "complaintTopLimit": ("عنصر", "عدد عناصر قائمة الشكاوى الأعلى المعروضة.", "Top complaints list limit."),
    "complaintCauseLimit": ("عنصر", "عدد مسببات الشكاوى المعروضة.", "Complaint causes list limit."),
    "lucidyaLimit": ("عنصر", "عدد اهتمامات لوسيديا المعروضة افتراضيًا.", "Default Lucidya interests limit."),
    "defaultFunnelServiceId": ("معرّف خدمة", "الخدمة الافتراضية لقمع هوت جار.", "Default Hotjar funnel service id."),
    "affinityBasePct": ("%", "نسبة أساسية لمعامل ارتباط الشرائح بالخدمات.", "Base affinity % for segment-service scaling."),
    "affinityRangePct": ("%", "مدى تغير معامل الارتباط.", "Affinity variation range %."),
}

INSTRUCTIONS = [
    ("purpose", "الغرض من القالب",
     "هذا المصنف هو قالب إدخال بيانات لوحة نما DXP ومواصفة الربط المشتركة بين فريق البيانات وفريق اللوحة. كل ورقة عملية تقابل مجموعة بيانات في اللوحة، والصفوف الحالية أمثلة منقولة من اللوحة الحالية قابلة للاستبدال بالبيانات الفعلية.",
     "Data-entry template for the Naama DXP dashboard and the shared linking spec. Current rows are examples copied from the live dashboard, to be replaced with real data."),
    ("header_rows", "قاعدة الصفوف الثلاثة الأولى",
     "الصف الأول: مفاتيح ثابتة إنجليزية بصيغة snake_case لا تُعدَّل أبدًا (هي ما يقرأه الربط الآلي). الصف الثاني: عناوين عربية للقراءة البشرية. البيانات تبدأ من الصف الثالث. لا تُدرج صفوفًا فوق الصف الثالث ولا تغيّر ترتيب الأعمدة أو أسماء الأوراق.",
     "Row 1: fixed English snake_case keys, never edit (machine linking reads them). Row 2: Arabic labels. Data starts at row 3. Do not insert rows above row 3 or reorder columns/sheets."),
    ("example_flag", "تمييز الأمثلة",
     "كل صف مثال حالي مظلَّل بلون كهرماني فاتح وقيمة is_example فيه TRUE. عند إدخال البيانات الفعلية: استبدل قيم الصف أو احذفه وأضف صفوفك، واجعل is_example = FALSE. لا تربط اللوحة بصفوف ما زالت TRUE.",
     "Example rows are shaded light amber with is_example=TRUE. Replace or delete them and set is_example=FALSE for real data. Never link the dashboard to rows still TRUE."),
    ("keys_relations", "المفاتيح والعلاقات",
     "حافظ على ثبات المعرّفات (service_id وitem_id وoption_id...) بعد اعتمادها؛ تغييرها يكسر الربط. خطوات_هوت_جار يرتبط بالخدمات عبر service_id، والتصنيف الفرعي يرتبط بالرئيسي عبر parent_option_id، وsource_ids في توافق_الفلاتر قائمة معرّفات من مصادر_البيانات مفصولة بفواصل.",
     "Keep IDs stable once adopted. Hotjar steps link via service_id; subClass via parent_option_id; source_ids is a comma-separated list from مصادر_البيانات."),
    ("fractions_vs_percent", "الكسور مقابل النسب المئوية",
     "انتبه للفرق: أعمدة fraction/pct_fraction/weight قيمها كسر بين 0 و1 (0.34 = 34%). أعمدة percent_points و*_pct في تقنيات/تحت_التحليل وbounce_rate_pct قيمها نقاط مئوية بين 0 و100 (34 = 34%). في ورقة توزيعات يحدد value_type تفسير value لكل صف.",
     "fraction/pct_fraction/weight are 0..1 (0.34=34%). percent_points and *_pct in tech/under-analysis/bounce are 0..100 (34=34%). In توزيعات, value_type defines how to read value."),
    ("distributions", "ورقة توزيعات",
     "كل التوزيعات العامة في ورقة واحدة يميّزها dataset_key. صفوف definition (حالات الطلب) بلا قيمة رقمية عمدًا. الأعمدة custom_* وfilter_name_* وbackground_color وservice_category تُعبَّأ فقط للمجموعات المعنية بها وتُترك فارغة لغيرها.",
     "All generic distributions share one sheet keyed by dataset_key. definition rows intentionally have no numeric value. custom_*/filter_name_*/background_color/service_category apply only to their groups."),
    ("services_hotjar", "الخدمات وخطوات هوت جار",
     "الخدمات: صف لكل خدمة شاملًا ملخص رحلتي هوت جار. الخطوات التفصيلية في خطوات_هوت_جار بمفتاح service_id+path_type+step_order. في الأمثلة الحالية 5 خدمات فقط لها رحلات هوت جار، وأعمدة سبب الرفض فارغة لأن المصدر الحالي لا يخزّنها صراحة — عبّئها من مصدر الشكاوى/الطلبات الفعلي.",
     "Services: one row per service incl. Hotjar summaries; step detail in خطوات_هوت_جار. Only 5 example services have Hotjar journeys; rejection-reason columns are blank because the current source does not store them explicitly."),
    ("filter_compat", "توافق الفلاتر ومصادرها",
     "توافق_الفلاتر: صف لكل حقل×فلتر بقيمة mode: applies/conditional/not. ملاحظة التسمية: age هنا يقابل ageGroup في خيارات_الفلاتر. عمود source_ids فارغ في الأمثلة ويُعبَّأ بمعرّفات المصادر الفعلية لكل حقل قبل الربط.",
     "One row per field x filter; mode applies/conditional/not. age here equals ageGroup in filter options. Fill source_ids with real source IDs before linking."),
    ("validation_protection", "التحقق والحماية",
     "الأوراق محمية دون كلمة مرور: صفا المفاتيح والعناوين وورقتا تعليمات وقاموس_البيانات مقفلة، وخلايا البيانات مفتوحة للتعبئة وإضافة الصفوف. القوائم المنسدلة والتحقق الرقمي مطبقة على صفوف البيانات وصفوف فارغة إضافية؛ تجاوز التحقق يعني أن الربط سيرفض الصف غالبًا.",
     "Sheets are protected with no password: key/label rows and the instructions/dictionary sheets are locked; data cells are open. Dropdowns and numeric validation cover data plus extra blank rows."),
    ("dates_colors", "التواريخ والألوان",
     "التواريخ بصيغة تاريخ فعلي في Excel (لا نص). الألوان بصيغة #RRGGBB. مفتاح الشهر في أشهر_الاتجاه بصيغة YYYY-MM مع تاريخ بداية الشهر في عموده.",
     "Dates as real Excel dates, colors as #RRGGBB, month_key as YYYY-MM."),
    ("adding_rows", "إضافة صفوف جديدة",
     "أضف الصفوف أسفل آخر صف بيانات مباشرة داخل نطاق الفلتر، وعبّئ الأعمدة الإلزامية (انظر قاموس_البيانات)، وحافظ على تفرّد المفتاح الأساسي لكل ورقة كما في workbook-spec.json. لا تترك صفوفًا فارغة وسط البيانات.",
     "Append rows directly below the last data row, fill required columns, keep primary keys unique, no blank rows inside data."),
    ("spec_file", "ملف المواصفة المرافق",
     "المواصفة الآلية الكاملة في database/workbook-spec.json (كل ورقة وعمود: المفتاح والعنوان والنوع والإلزام والقيم المسموحة والعلاقة والوصف)، وورقة قاموس_البيانات نسخة مقروءة منها داخل المصنف. أي تغيير في بنية القالب يجب أن ينعكس في المواصفة أولًا ثم يُعاد توليد المصنف بسكربت build_excel_template.py.",
     "Full machine spec in database/workbook-spec.json; قاموس_البيانات is its readable copy. Change the spec first, then regenerate with build_excel_template.py."),
    ("no_secrets", "لا أسرار في القالب",
     "لا تضع في هذا المصنف كلمات مرور أو مفاتيح API أو بيانات شخصية للمستفيدين؛ القالب للبيانات التجميعية والتعريفات فقط.",
     "No passwords, API keys or beneficiary personal data; aggregate data and definitions only."),
]


def build_rows(data: dict) -> dict:
    """Return {sheet_key: [row dicts]} of current examples (is_example=True)."""
    rows = {}
    rows["instructions"] = [
        {"section_key": k, "title_ar": t, "body_ar": ar, "body_en": en}
        for k, t, ar, en in INSTRUCTIONS]

    params = []
    for key, val in data["PLATFORM_PARAMS"].items():
        unit, dar, den = PARAM_META.get(key, ("", "", ""))
        if isinstance(val, bool):
            vtype, value = "text", str(val)
        elif isinstance(val, int):
            vtype, value = "integer", val
        elif isinstance(val, float):
            vtype, value = "decimal", val
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(val)):
            vtype, value = "date", date.fromisoformat(val)
        else:
            vtype, value = "text", val
        params.append({"param_key": key, "value": value, "value_type": vtype,
                       "unit": unit, "description_ar": dar, "description_en": den,
                       "is_example": True})
    rows["platform_params"] = params

    services, steps = [], []
    for svc in data["SERVICES"]:
        hc, hi = svc.get("hotjarCompleted") or {}, svc.get("hotjarIncomplete") or {}
        rr, rj = svc.get("returnReason") or {}, svc.get("rejectionReason") or {}
        pf, cc = svc.get("problemField") or {}, svc.get("complaintCause") or {}
        services.append({
            "service_id": svc["id"], "name_ar": svc.get("ar"), "name_en": svc.get("en"),
            "service_category": svc.get("svcCat"), "main_class": svc.get("mainClass"),
            "sub_class": svc.get("subClass"), "requests": svc.get("requests"),
            "completed": svc.get("completed"), "in_progress": svc.get("in_progress"),
            "returned": svc.get("returned"), "rejected": svc.get("rejected"),
            "draft": svc.get("draft"), "visits": svc.get("visits"),
            "requesting_beneficiaries": svc.get("reqBen"),
            "visiting_beneficiaries": svc.get("visBen"),
            "bounce_rate_pct": svc.get("bounceRate"), "favorites": svc.get("favorites"),
            "searches": svc.get("searches"), "avg_completion_sec": svc.get("avgSec"),
            "total_hours": svc.get("totalHours"), "speed_group": svc.get("speedGroup"),
            "rating": svc.get("rating"), "complaints": svc.get("complaints"),
            "lucidya_positive": svc.get("lucidyaPos"), "lucidya_negative": svc.get("lucidyaNeg"),
            "lucidya_interactions": svc.get("lucidyaInt"),
            "return_reason_ar": rr.get("ar"), "return_reason_en": rr.get("en"),
            "return_reason_count": rr.get("count"),
            "rejection_reason_ar": rj.get("ar"), "rejection_reason_en": rj.get("en"),
            "rejection_reason_count": rj.get("count"),
            "problem_field_ar": pf.get("ar"), "problem_field_en": pf.get("en"),
            "problem_field_custom_count": blank(pf.get("customCount")),
            "complaint_cause_ar": cc.get("ar"), "complaint_cause_en": cc.get("en"),
            "hotjar_completed_total_text_ar": (hc.get("totalText") or {}).get("ar"),
            "hotjar_completed_total_text_en": (hc.get("totalText") or {}).get("en"),
            "hotjar_completed_beneficiaries": hc.get("beneficiaries"),
            "hotjar_completed_completed_count": hc.get("completedCount"),
            "hotjar_completed_usage_count": hc.get("usageCount"),
            "hotjar_completed_requests_count": hc.get("requestsCount"),
            "hotjar_incomplete_total_text_ar": (hi.get("totalText") or {}).get("ar"),
            "hotjar_incomplete_total_text_en": (hi.get("totalText") or {}).get("en"),
            "hotjar_incomplete_challenge_step_ar": (hi.get("challengeStep") or {}).get("ar"),
            "hotjar_incomplete_challenge_step_en": (hi.get("challengeStep") or {}).get("en"),
            "hotjar_incomplete_dropoff_point_ar": (hi.get("dropoffPoint") or {}).get("ar"),
            "hotjar_incomplete_dropoff_point_en": (hi.get("dropoffPoint") or {}).get("en"),
            "hotjar_incomplete_beneficiaries": hi.get("beneficiaries"),
            "hotjar_incomplete_incomplete_count": hi.get("incompleteCount"),
            "hotjar_incomplete_usage_count": hi.get("usageCount"),
            "hotjar_incomplete_requests_count": hi.get("requestsCount"),
            "is_hidden": bool(svc.get("hidden", False)), "is_example": True})
        for path_type, journey in (("completed", hc), ("incomplete", hi)):
            for idx, st in enumerate(journey.get("steps") or [], 1):
                steps.append({"service_id": svc["id"], "path_type": path_type,
                              "step_order": idx, "step_name_ar": st.get("ar"),
                              "step_name_en": st.get("en"), "step_seconds": st.get("sec"),
                              "is_challenge": bool(st.get("isChallenge", False)),
                              "is_example": True})
    rows["services"], rows["hotjar_steps"] = services, steps

    dist = []
    def add_dist(dataset, items, value_type, value_of=lambda it: it.get("pct"), extra=None):
        for idx, it in enumerate(items, 1):
            row = {"dataset_key": dataset,
                   "item_id": it.get("id") or slug(it.get("en", ""), f"{dataset}_{idx}"),
                   "name_ar": it.get("ar"), "name_en": it.get("en"),
                   "value_type": value_type, "value": blank(value_of(it)),
                   "color": it.get("color") or it.get("col"), "sort_order": idx,
                   "is_hidden": bool(it.get("hidden", False)), "is_example": True}
            if extra:
                row.update(extra(it))
            dist.append(row)
    add_dist("nationalities", data["NATIONALITIES"], "fraction")
    add_dist("delegation_statuses", data["DELEGATION_STATUSES"], "fraction")
    add_dist("delegation_types", data["DELEGATION_TYPES"], "fraction")
    add_dist("license_types", data["LICENSE_TYPES"], "fraction")
    add_dist("lucidya_interests", data["LUCIDYA_INTERESTS"], "percent_points")
    add_dist("ben_categories", data["BEN_CATEGORIES"], "fraction")
    add_dist("residency_items", data["RESIDENCY_ITEMS"], "fraction",
             extra=lambda it: {"background_color": it.get("bg")})
    add_dist("license_sectors", data["LICENSE_SECTORS"], "count",
             value_of=lambda it: it.get("customVal"),
             extra=lambda it: {"service_category": it.get("svcCat")})
    add_dist("channels", data["CHANNELS_LIST"], "fraction",
             extra=lambda it: {"filter_name_ar": it.get("filterAr"),
                               "filter_name_en": it.get("filterEn")})
    add_dist("request_status_defs", data["REQUEST_STATUS_DEFS"], "definition",
             value_of=lambda it: None)
    add_dist("req_by_ben_groups", data["REQ_BY_BEN_GROUPS"], "fraction",
             extra=lambda it: {"custom_count": blank(it.get("customCount")),
                               "custom_top_service_ar": blank(it.get("customTopSvcAr")),
                               "custom_top_service_en": blank(it.get("customTopSvcEn")),
                               "custom_top_count": blank(it.get("customTopCount"))})
    rows["distributions"] = dist

    rows["geo"] = [{"country_ar": g.get("countryAr"), "country_en": g.get("countryEn"),
                    "city_ar": g.get("cityAr"), "city_en": g.get("cityEn"),
                    "pct_fraction": g.get("pct"),
                    "custom_visits": blank(g.get("customVisits")),
                    "custom_beneficiaries": blank(g.get("customBeneficiaries")),
                    "sort_order": i, "is_hidden": bool(g.get("hidden", False)),
                    "is_example": True}
                   for i, g in enumerate(data["GEO_LOCATIONS"], 1)]

    tech = []
    for category, items in data["TECH_STACK_DATA"].items():
        for i, it in enumerate(items, 1):
            tech.append({"category": category,
                         "item_id": it.get("id") or slug(it.get("en", ""), f"{category}_{i}"),
                         "name_ar": it.get("ar"), "name_en": it.get("en"),
                         "color": it.get("color"), "all_pct": it.get("all"),
                         "portal_pct": it.get("naama_portal"), "app_pct": it.get("naama_app"),
                         "tawakkalna_pct": it.get("tawakkalna"), "sort_order": i,
                         "is_hidden": bool(it.get("hidden", False)), "is_example": True})
    rows["tech_stack"] = tech

    rows["surveys"] = [{"survey_id": f"survey_{i}", "name_ar": s.get("ar"),
                        "name_en": s.get("en"), "interactions": s.get("interactions"),
                        "status_ar": s.get("statusAr"), "status_en": s.get("statusEn"),
                        "sort_order": i, "is_hidden": bool(s.get("hidden", False)),
                        "is_example": True}
                       for i, s in enumerate(data["SURVEYS"], 1)]

    rows["under_analysis"] = [
        {"item_id": slug(u.get("en", ""), f"under_analysis_{i}"),
         "service_category": u.get("svcCat"), "name_ar": u.get("ar"), "name_en": u.get("en"),
         "stage_ar": u.get("stageAr"), "stage_en": u.get("stageEn"),
         "progress_pct": u.get("progress"), "sort_order": i,
         "is_hidden": bool(u.get("hidden", False)), "is_example": True}
        for i, u in enumerate(data["UNDER_ANALYSIS"], 1)]

    integrations = []
    for group, items in data["INTEGRATIONS_DATA"].items():
        for i, it in enumerate(items, 1):
            integrations.append({"group_key": group,
                                 "item_id": slug(it.get("en", ""), f"{group}_{i}"),
                                 "name_ar": it.get("ar"), "name_en": it.get("en"),
                                 "domain_ar": it.get("domainAr"), "domain_en": it.get("domainEn"),
                                 "status": it.get("status"), "sync_method": it.get("sync"),
                                 "sort_order": i, "is_hidden": bool(it.get("hidden", False)),
                                 "is_example": True})
    rows["integrations"] = integrations

    options = []
    for filter_id, items in data["FILTER_OPTS"].items():
        for i, it in enumerate(items, 1):
            options.append({"filter_id": filter_id, "option_id": it.get("id"),
                            "parent_option_id": it.get("main"), "name_ar": it.get("ar"),
                            "name_en": it.get("en"), "weight": it.get("w"),
                            "sort_order": i, "is_hidden": bool(it.get("hidden", False)),
                            "is_example": True})
    rows["filter_options"] = options

    compat = []
    for field_id, meta in data["FILTER_APPLICABILITY"].items():
        for fdef in data["FILTER_DEFS"]:
            fid = fdef["key"]
            mode = ("applies" if fid in meta.get("applies", [])
                    else "conditional" if fid in meta.get("conditional", []) else "not")
            compat.append({"field_id": field_id, "field_name_ar": meta.get("ar"),
                           "field_name_en": meta.get("en"), "filter_id": fid, "mode": mode,
                           "note_ar": blank(meta.get("noteAr")),
                           "note_en": blank(meta.get("noteEn")),
                           "source_ids": None, "is_example": True})
    rows["filter_applicability"] = compat

    rows["data_sources"] = [{"source_id": s.get("id"), "name_ar": s.get("ar"),
                             "name_en": s.get("en"), "is_builtin": bool(s.get("builtin", False)),
                             "is_hidden": bool(s.get("hidden", False)), "is_example": True}
                            for s in data["DEFAULT_DATA_SOURCES"]]

    months = []
    for i, m in enumerate(data["MONTHS"], 1):
        y, mo = (int(x) for x in m["key"].split("-"))
        months.append({"month_key": m["key"], "month_start_date": date(y, mo, 1),
                       "name_ar": m.get("ar"), "name_en": m.get("en"),
                       "factor": m.get("factor"), "sort_order": i, "is_example": True})
    rows["trend_months"] = months
    return rows


def dictionary_rows() -> list:
    out = []
    for sheet in SCHEMA:
        for col in sheet["columns"]:
            allowed = col["allowed"]
            out.append({"sheet_name": sheet["name"], "column_key": col["key"],
                        "label_ar": col["label_ar"], "data_type": col["type"],
                        "required": col["required"],
                        "allowed_values": ", ".join(str(a) for a in allowed) if allowed else None,
                        "relation": col["relation"], "description_ar": col["description_ar"],
                        "is_example": False})
    return out

# ------------------------------------------------------------ workbook write
KEY_FILL = PatternFill("solid", fgColor="14573A")
LABEL_FILL = PatternFill("solid", fgColor="D9EAD3")
EXAMPLE_FILL = PatternFill("solid", fgColor="FFF4D6")
THIN = Side(style="thin", color="C8D2C8")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
EXTRA_BLANK_ROWS = 200  # validated/unlocked rows below the examples for entry

NUMBER_FORMATS = {"integer": '#,##0', "decimal": '#,##0.00', "fraction": '0.0000',
                  "percent_points": '0.0', "rating": '0.0', "factor": '0.00',
                  "date": 'yyyy-mm-dd'}


def add_validation(ws, col, col_idx, last_row):
    """Dropdown / numeric / date validation for one column, rows 3..last_row."""
    letter = get_column_letter(col_idx)
    rng = f"{letter}3:{letter}{last_row}"
    typ, allowed = col["type"], col["allowed"]
    dv = None
    if typ == "boolean" or (typ == "enum" and allowed):
        vals = allowed if typ == "enum" else [True, False]
        dv = DataValidation(type="list",
                            formula1='"' + ",".join(str(v).upper() if isinstance(v, bool) else str(v)
                                                    for v in vals) + '"',
                            allow_blank=True, showDropDown=False,
                            promptTitle="قيم مسموحة", prompt="اختر من القائمة.",
                            errorTitle="قيمة غير مسموحة", error="اختر قيمة من القائمة المنسدلة.")
    elif typ == "integer":
        dv = DataValidation(type="whole", operator="greaterThanOrEqual", formula1="0",
                            allow_blank=True, errorTitle="رقم غير صالح",
                            error="أدخل عددًا صحيحًا غير سالب.")
    elif typ in ("fraction",):
        dv = DataValidation(type="decimal", operator="between", formula1="0", formula2="1",
                            allow_blank=True, errorTitle="كسر غير صالح",
                            error="أدخل كسرًا بين 0 و1 (0.34 = 34%).")
    elif typ == "percent_points":
        dv = DataValidation(type="decimal", operator="between", formula1="0", formula2="100",
                            allow_blank=True, errorTitle="نسبة غير صالحة",
                            error="أدخل نسبة بين 0 و100.")
    elif typ == "rating":
        dv = DataValidation(type="decimal", operator="between", formula1="0", formula2="5",
                            allow_blank=True, errorTitle="تقييم غير صالح",
                            error="أدخل تقييمًا بين 0 و5.")
    elif typ == "factor":
        dv = DataValidation(type="decimal", operator="between", formula1="0.0001", formula2="10",
                            allow_blank=True, errorTitle="معامل غير صالح",
                            error="أدخل معاملًا أكبر من صفر.")
    elif typ == "decimal":
        dv = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0",
                            allow_blank=True, errorTitle="رقم غير صالح",
                            error="أدخل رقمًا غير سالب.")
    elif typ == "date":
        dv = DataValidation(type="date", operator="between",
                            formula1="DATE(2020,1,1)", formula2="DATE(2035,12,31)",
                            allow_blank=True, errorTitle="تاريخ غير صالح",
                            error="أدخل تاريخًا فعليًا بين 2020 و2035.")
    elif typ == "color_hex":
        dv = DataValidation(type="textLength", operator="equal", formula1="7",
                            allow_blank=True, errorTitle="لون غير صالح",
                            error="أدخل لونًا بصيغة #RRGGBB (7 أحرف).")
    if dv is not None:
        dv.sqref = rng
        ws.add_data_validation(dv)
    return dv is not None


def write_workbook(rows_by_key: dict, out_path: Path) -> dict:
    wb = Workbook()
    wb.remove(wb.active)
    stats = {}
    for sheet in SCHEMA:
        ws = wb.create_sheet(sheet["name"])
        ws.sheet_view.rightToLeft = True
        ws.sheet_properties.tabColor = sheet["tab"]
        cols = sheet["columns"]
        rows = rows_by_key[sheet["key"]]
        protected_all = sheet.get("protected_all", False)
        last_entry_row = 2 + len(rows) + (0 if protected_all else EXTRA_BLANK_ROWS)

        for idx, col in enumerate(cols, 1):
            letter = get_column_letter(idx)
            ws.column_dimensions[letter].width = col["width"]
            key_cell = ws.cell(row=1, column=idx, value=col["key"])
            key_cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            key_cell.fill = KEY_FILL
            key_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            key_cell.border = BORDER
            key_cell.protection = Protection(locked=True)
            label_cell = ws.cell(row=2, column=idx, value=col["label_ar"]
                                 + (" *" if col["required"] else ""))
            label_cell.font = Font(name="Calibri", size=11, bold=True, color="14573A")
            label_cell.fill = LABEL_FILL
            label_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            label_cell.border = BORDER
            label_cell.protection = Protection(locked=True)
        ws.row_dimensions[1].height = 30
        ws.row_dimensions[2].height = 36

        for r, row in enumerate(rows, 3):
            is_example = bool(row.get("is_example"))
            for idx, col in enumerate(cols, 1):
                cell = ws.cell(row=r, column=idx, value=row.get(col["key"]))
                cell.font = Font(name="Calibri", size=11)
                cell.border = BORDER
                cell.alignment = Alignment(vertical="center", wrap_text=True,
                                           horizontal="right" if col["type"] in
                                           ("string", "enum", "mixed", "color_hex") else "center")
                if col["type"] in NUMBER_FORMATS:
                    cell.number_format = NUMBER_FORMATS[col["type"]]
                if is_example and not protected_all:
                    cell.fill = EXAMPLE_FILL
                cell.protection = Protection(locked=protected_all)
            ws.row_dimensions[r].height = 30 if sheet["key"] in ("instructions",) else 21
        if sheet["key"] == "instructions":
            for r in range(3, 3 + len(rows)):
                ws.row_dimensions[r].height = 62

        # Unlock + validate blank entry rows below the examples.
        validations = 0
        if not protected_all:
            for r in range(3 + len(rows), last_entry_row + 1):
                for idx in range(1, len(cols) + 1):
                    ws.cell(row=r, column=idx).protection = Protection(locked=False)
            for idx, col in enumerate(cols, 1):
                if add_validation(ws, col, idx, last_entry_row):
                    validations += 1

        ws.freeze_panes = sheet["freeze"]
        ws.auto_filter.ref = f"A2:{get_column_letter(len(cols))}{2 + len(rows)}"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.print_title_rows = "1:2"
        # Protection with NO password: headers/reference locked, data entry open.
        ws.protection.sheet = True
        # no password set: protection is a guardrail, not a lock
        ws.protection.autoFilter = False   # allow using filters
        ws.protection.sort = False         # allow sorting
        ws.protection.insertRows = False   # allow adding rows
        ws.protection.deleteRows = False
        ws.protection.formatCells = False
        ws.protection.selectLockedCells = False
        ws.protection.selectUnlockedCells = False
        stats[sheet["name"]] = {"columns": len(cols), "data_rows": len(rows),
                                "validations": validations}
    wb.active = wb["تعليمات"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return stats


# --------------------------------------------------------------------- spec
def build_spec() -> dict:
    return {
        "spec_version": "1.0.0",
        "title_ar": "مواصفة مصنف بيانات لوحة نما DXP",
        "title_en": "Naama DXP dashboard workbook specification",
        "workbook_file": "naama-dxp-data-template.xlsx",
        "source_file": "index.html",
        "conventions": {
            "sheet_names_are_fixed": True,
            "row_1": "Fixed English snake_case column keys. Never edit, reorder or translate; automated linking reads row 1.",
            "row_2": "Arabic human-readable labels; a trailing ' *' marks a required column.",
            "data_starts_at_row": 3,
            "example_rows": "Current dashboard values copied as examples: light-amber fill and is_example=TRUE. Replace/delete them and set is_example=FALSE for real data; never link rows still TRUE.",
            "fraction_vs_percent_points": "fraction/pct_fraction/weight values are 0..1 (0.34=34%). percent_points and *_pct (tech, under-analysis, bounce_rate_pct) are 0..100 (34=34%). In توزيعات, value_type says how to read value.",
            "booleans": "TRUE/FALSE.",
            "dates": "Real Excel dates (yyyy-mm-dd display), never text.",
            "colors": "#RRGGBB hex strings.",
            "ids": "Stable snake_case identifiers; changing an adopted ID breaks linking.",
            "protection": "Sheets protected with no password: rows 1-2 and the تعليمات/قاموس_البيانات sheets locked; data cells unlocked, filters/sorting/row insertion allowed.",
            "known_source_gaps": [
                "SERVICES rejectionReason is not stored explicitly in index.html (runtime fallback generates it), so rejection_reason_* example cells are blank.",
                "Only 5 of 12 example services carry Hotjar journeys in the source.",
                "FILTER_APPLICABILITY has no source mapping, so توافق_الفلاتر.source_ids examples are blank.",
                "Filter id naming: توافق_الفلاتر uses 'age' (FILTER_DEFS) while خيارات_الفلاتر uses 'ageGroup' (FILTER_OPTS); they are the same filter.",
            ],
        },
        "sheets": [
            {"name": s["name"], "key": s["key"], "purpose_ar": s["purpose_ar"],
             "purpose_en": s["purpose_en"], "source_constants": s["source_constants"],
             "primary_key": s["primary_key"],
             "columns": [{k: c[k] for k in ("key", "label_ar", "type", "required",
                                            "allowed", "relation", "description_ar")}
                         for c in s["columns"]]}
            for s in SCHEMA],
    }


def build_readme(stats: dict) -> str:
    lines = [
        "# قالب بيانات لوحة نما DXP — Excel + مواصفة الربط",
        "",
        "قالب إدخال بيانات للمستخدم ومواصفة ربط مشتركة بين فريق البيانات وفريق اللوحة،",
        "مولّد آليًا من الثوابت الحالية في `index.html` دون تعديله.",
        "",
        "## الملفات",
        "",
        "| الملف | الوصف |",
        "|---|---|",
        "| `your_files/naama-dxp-data-template.xlsx` | مصنف Excel الذي يعبّئه المستخدم (15 ورقة، RTL). |",
        "| `database/workbook-spec.json` | المواصفة الآلية: كل ورقة وعمود (key، عنوان عربي، نوع، إلزام، قيم مسموحة، علاقة، وصف). |",
        "| `database/build_excel_template.py` | سكربت إعادة التوليد من `index.html`. |",
        "| `database/excel-template-README.md` | هذا الملف. |",
        "",
        "## قواعد التعبئة (مختصرة — التفصيل في ورقة «تعليمات»)",
        "",
        "- **الصف الأول** مفاتيح إنجليزية ثابتة `snake_case` لا تُعدَّل؛ **الصف الثاني** عناوين عربية (`*` = إلزامي)؛ **البيانات من الصف الثالث**.",
        "- الصفوف الحالية **أمثلة** من اللوحة الحالية: مظللة كهرمانيًا و`is_example=TRUE`. استبدلها واجعل `is_example=FALSE` للبيانات الفعلية.",
        "- **الكسور** (`fraction`/`pct_fraction`/`weight`) بين 0 و1، و**النسب** (`percent_points` وأعمدة `*_pct`) بين 0 و100. في «توزيعات» يحدد `value_type` تفسير `value`.",
        "- الأوراق محمية **دون كلمة مرور**: صفا المفاتيح/العناوين وورقتا «تعليمات» و«قاموس_البيانات» مقفلة، وخلايا البيانات مفتوحة مع قوائم منسدلة وتحقق رقمي/تاريخي على صفوف إضافية فارغة.",
        "- لا أسرار ولا بيانات شخصية في المصنف؛ بيانات تجميعية وتعريفات فقط.",
        "",
        "## الأوراق",
        "",
        "| الورقة | الأعمدة | صفوف الأمثلة | الغرض |",
        "|---|---:|---:|---|",
    ]
    for s in SCHEMA:
        st = stats[s["name"]]
        lines.append(f"| {s['name']} | {st['columns']} | {st['data_rows']} | {s['purpose_ar']} |")
    lines += [
        "",
        "## ملاحظات ربط مهمة",
        "",
        "- `خطوات_هوت_جار` مفتاحها `service_id + path_type + step_order` وترتبط بـ«الخدمات».",
        "- في الأمثلة: 12 خدمة، 5 فقط لها رحلتا هوت جار في المصدر الحالي؛ أعمدة `rejection_reason_*` فارغة لأن المصدر لا يخزّن سبب الرفض صراحة (يُولّد بديل وقت التشغيل) — تُعبَّأ من المصدر الفعلي.",
        "- `توافق_الفلاتر.source_ids` فارغ في الأمثلة (لا ربط مصادر صريح في المصدر الحالي) ويُعبَّأ بمعرّفات من «مصادر_البيانات» مفصولة بفواصل.",
        "- تسمية فلتر العمر: `age` في «توافق_الفلاتر» = `ageGroup` في «خيارات_الفلاتر» (نفس الفلتر، اختلاف تسمية في المصدر).",
        "- صفوف `request_status_defs` في «توزيعات» من نوع `definition` بلا قيمة رقمية عمدًا (تعريف أسماء/ألوان الحالات).",
        "",
        "## إعادة التوليد",
        "",
        "```bash",
        "python3 database/build_excel_template.py",
        "```",
        "",
        "يتطلب Python 3 + `openpyxl` وNode.js (لتحليل الثوابت الحرفية المستخرجة فقط؛ لا يُنفَّذ كود الصفحة).",
        "أي تغيير بنيوي يبدأ من مخطط `SCHEMA` في السكربت ثم يُعاد التوليد، فتتحدث المواصفة وقاموس البيانات تلقائيًا.",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------- verify
def verify(xlsx: Path, spec: dict) -> dict:
    from openpyxl import load_workbook
    wb = load_workbook(xlsx)
    expected = [s["name"] for s in SCHEMA]
    assert wb.sheetnames == expected, f"sheet names/order mismatch: {wb.sheetnames}"
    report = {}
    for sheet in SCHEMA:
        ws = wb[sheet["name"]]
        keys = [ws.cell(row=1, column=i).value for i in range(1, len(sheet["columns"]) + 1)]
        assert keys == [c["key"] for c in sheet["columns"]], f"{sheet['name']}: row-1 keys mismatch"
        assert ws.sheet_view.rightToLeft, f"{sheet['name']}: not RTL"
        assert ws.protection.sheet and not ws.protection.password, f"{sheet['name']}: protection"
        assert ws.cell(row=1, column=1).protection.locked, f"{sheet['name']}: header not locked"
        data_rows = 0
        for r in range(3, ws.max_row + 1):
            if any(ws.cell(row=r, column=i).value is not None
                   for i in range(1, len(sheet["columns"]) + 1)):
                data_rows += 1
        if not sheet.get("protected_all"):
            assert not ws.cell(row=3, column=1).protection.locked, \
                f"{sheet['name']}: data cells must be unlocked"
            assert len(ws.data_validations.dataValidation) > 0, \
                f"{sheet['name']}: no data validations"
        report[sheet["name"]] = {"columns": len(sheet["columns"]), "data_rows": data_rows,
                                 "validations": len(ws.data_validations.dataValidation),
                                 "freeze": ws.freeze_panes, "filter": ws.auto_filter.ref}
    assert len(spec["sheets"]) == len(SCHEMA)
    return report


def main(argv=None) -> int:
    here = Path(__file__).resolve()
    project = here.parents[1]          # ~/workspace/projects/MewaDashboard
    workspace = here.parents[3]        # ~/workspace
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--index", type=Path, default=project / "index.html")
    ap.add_argument("--xlsx", type=Path,
                    default=workspace / "your_files" / "naama-dxp-data-template.xlsx")
    ap.add_argument("--spec", type=Path, default=here.parent / "workbook-spec.json")
    ap.add_argument("--readme", type=Path, default=here.parent / "excel-template-README.md")
    args = ap.parse_args(argv)

    data = load_source_data(args.index)
    rows = build_rows(data)
    rows["data_dictionary"] = dictionary_rows()
    stats = write_workbook(rows, args.xlsx)
    spec = build_spec()
    args.spec.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.readme.write_text(build_readme(stats), encoding="utf-8")
    report = verify(args.xlsx, spec)
    print(f"OK  xlsx={args.xlsx}  spec={args.spec}  readme={args.readme}")
    for name, r in report.items():
        print(f"  {name}: cols={r['columns']} data_rows={r['data_rows']} "
              f"validations={r['validations']} freeze={r['freeze']} filter={r['filter']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
