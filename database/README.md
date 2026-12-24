# قاعدة بيانات لوحة نما DXP — PostgreSQL / Supabase

تصميم قاعدة بيانات كاملة لبيانات لوحة نما DXP الحالية في `index.html` (إعدادات الإصدار 5:
6 أقسام + صفحة تكاملات، 49 حقلًا/بطاقة، 11 فلترًا)، مع مراعاة متطلبات
`dxp_project_tracker.pdf` / CSV قدر الإمكان.

> **تحذير البيانات التجريبية:** كل القيم في `seed.sql` مستخرجة من `index.html` الحالي
> وهي قيم محاكاة/توضيحية **ليست بيانات حقيقية** من منصة نما أو مستودع DXP.
> كل صف مزروع يحمل `is_demo = true` حتى يمكن حذفه/أرشفته قبل الإنتاج (§11).
> لا توجد في أي ملف هنا كلمات مرور أو مفاتيح أو أسرار.

## 1) الملفات

| الملف | الغرض | ترتيب التشغيل |
|---|---|---|
| `database/schema.sql` | الجداول والعلاقات والقيود والفهارس والتريغرات وRLS والمنح | 1 |
| `database/seed.sql` | بيانات حالية كأمثلة (demo) + الأدوار والصلاحيات؛ قابل لإعادة التشغيل (upsert) | 2 |
| `database/README.md` | هذا الدليل | — |

لم يُعدَّل `index.html` ولا ملفات Excel/CSV ولا `README.md` الرئيسي.

## 2) فصل الطبقات (أهم قرار تصميمي)

| الطبقة | أين تعيش | أمثلة |
|---|---|---|
| **بيانات العرض/المحتوى** | جداول `content_*` و`ui_texts` و`theme_settings` و`dashboard_fields` و`filters/filter_options` | عناوين الأقسام والبطاقات، النصوص عربي/إنجليزي، الألوان والهوية، ترتيب/إخفاء العناصر، خيارات الفلاتر وأوزانها |
| **المحتوى المقاس (الحقائق)** | جداول `*_facts` و`service_period_metrics` و`hotjar_*` و`kpi_facts` | طلبات، زيارات، ارتداد، شكاوى، تقييمات… كتجميعات لفترة، بلا أي بيانات شخصية |
| **الهوية والمستخدمون** | Supabase Auth (`auth.users`) + `profiles` و`roles/permissions` | تسجيل الدخول وكلمات المرور عند Supabase فقط؛ عندنا الملف الشخصي والأدوار |
| **الأسرار** | **لا تُخزَّن في القاعدة إطلاقًا** | مفتاح `service_role` في متغيرات بيئة الخادم فقط (Vercel Server/Functions)، ولا يصل للمتصفح أبدًا. قيود CHECK ترفض مفاتيح إعدادات مثل `password/secret/token` في `theme_settings` و`content_snapshots` |

قواعد عامة:

- **مفاتيح نصية مستقرة** متوافقة مع Excel: `service_id`، `filter_id`، `option_id`،
  `source_id`، `field_id`… (نوع `stable_key`: حروف صغيرة وأرقام و`_+.-`).
  لا يُعاد استخدام مفتاح لمعنى آخر أبدًا؛ الإخفاء بـ`is_hidden` والأرشفة بـ`publication_status='archived'`.
- كل جدول مرجعي/محتوى/حقيقة يحمل `publication_status` (`draft/published/archived`)،
  و`is_demo`، و`created_at/updated_at` (يُحدَّث تلقائيًا بتريغر).
- الحقائق **تجميعات فترة** فقط (`reporting_periods`)؛ لا صفوف لمستفيدين أفراد ولا PII.
- في جداول الحقائق: **البُعد الفارغ `null` يعني «الكل»** عبر ذلك البُعد.
  لا تخلط صفوف الإجمالي وصفوف التفصيل لنفس الفترة والمصدر عند التحميل.
  التفرد مضمون بـ`UNIQUE NULLS NOT DISTINCT` (PostgreSQL 15+).

## 3) مخطط العلاقات (ERD)

```mermaid
erDiagram
  auth_users ||--|| profiles : "1:1"
  profiles ||--o{ profile_roles : has
  roles ||--o{ profile_roles : grants
  roles ||--o{ role_permissions : has
  permissions ||--o{ role_permissions : ""
  profiles ||--o{ profile_permissions : "allow/deny"
  data_sources ||--o{ services : source
  service_categories ||--o{ services : svc_cat
  service_main_classes ||--o{ service_sub_classes : contains
  service_main_classes ||--o{ services : main_class
  service_sub_classes ||--o{ services : sub_class
  reporting_periods ||--o{ service_period_metrics : period
  services ||--o{ service_period_metrics : service
  reporting_periods ||--o{ request_facts : period
  services ||--o{ request_facts : service
  channels ||--o{ request_facts : channel
  request_statuses ||--o{ request_facts : status
  beneficiary_categories ||--o{ beneficiary_facts : ben_cat
  residency_types ||--o{ beneficiary_facts : residency
  special_groups ||--o{ beneficiary_facts : "special/Waqar"
  delegation_statuses ||--o{ delegation_facts : status
  delegation_types ||--o{ delegation_facts : type
  license_types ||--o{ license_facts : type
  services ||--o{ return_rejection_reasons : "top reason"
  return_rejection_reasons ||--o{ return_rejection_facts : reason
  problem_fields ||--o{ problem_field_facts : field
  geo_locations ||--o{ hotjar_geo_facts : location
  tech_items ||--o{ hotjar_tech_facts : tech
  services ||--o{ hotjar_journeys : service
  hotjar_journeys ||--o{ hotjar_journey_steps : steps
  lucidya_topics ||--o{ lucidya_facts : topic
  complaint_causes ||--o{ complaint_facts : cause
  surveys ||--o{ survey_facts : survey
  filters ||--o{ filter_options : options
  filter_options ||--o{ filter_options : "parent option"
  content_sections ||--o{ content_cards : cards
  dashboard_fields ||--o{ content_cards : field
  content_cards ||--o{ content_items : items
  dashboard_fields ||--o{ field_filter_applicability : field
  filters ||--o{ field_filter_applicability : filter
  dashboard_fields ||--o{ field_data_sources : field
  data_sources ||--o{ field_data_sources : source
  content_sections ||--o{ section_data_sources : section
  data_sources ||--o{ section_data_sources : source
  dashboard_fields ||--o{ kpi_facts : field
  integrations }o--|| data_sources : source
  import_batches ||--o{ raw_import_rows : rows
  import_batches ||--o{ import_errors : errors
```

نصيًا: الخدمة تنتمي لفئة (`svc_cat`) وتصنيف رئيسي وفرعي (الفرعي تابع لرئيسيه بقيد FK مركّب)،
وكل حقيقة ترتبط بفترة ومصدر وبُعد أو أكثر (خدمة/قناة/حالة/ديموغرافيا)،
وكل حقل من الـ49 يرتبط بقسم وبمصادر بيانات وبصف توافق لكل فلتر من الـ11،
والبطاقات تربط القسم بالحقل وتحمل عناصر ديناميكية، والاستيراد يمر بـ`staging` قبل النشر.

## 4) جدول العلاقات الأساسية

| العلاقة | النوع | ملاحظة |
|---|---|---|
| `profiles.id → auth.users.id` | 1:1 | حذف مستخدم Auth يحذف ملفه (cascade) |
| `profile_roles / role_permissions / profile_permissions` | M:N | `effect='deny'` يتغلب على أي منح |
| `service_sub_classes.main_class_id → service_main_classes` | N:1 | و`services(sub_class_id, main_class_id)` FK مركّب يمنع فرعيًا من رئيسي آخر |
| `services.category_id/main_class_id/sub_class_id/source_id` | N:1 | قابلة للفراغ أثناء الحصر |
| `filter_options(filter_id, option_id)` + `parent_*` | ذاتية | خيارات متسلسلة: `sub_class` تابع لخيار `main_class` |
| `field_filter_applicability(field_id, filter_id)` | M:N بصفات | `applies/conditional/not_applicable` + ملاحظة عربي/إنجليزي |
| `field_data_sources` / `section_data_sources` | M:N | شارة المصدر تُشتق منها لا من نص حر |
| `content_cards.section_id/field_id`، `content_items.card_id/parent_item_id` | N:1 / ذاتية | محتوى ديناميكي: قوائم وجداول ونقاط رسوم |
| كل `*_facts.period_id → reporting_periods` و`source_id → data_sources` | N:1 | أبعاد أخرى اختيارية (`null` = الكل) |
| `hotjar_journeys → hotjar_journey_steps` | 1:N | خطوات مرقمة + علم خطوة التحدي/نقطة التوقف |
| `staging.import_batches → raw_import_rows / import_errors` | 1:N | خاص، لا يصل إليه anon/authenticated |
| `audit_log.actor_id → profiles` | N:1 | `batch_id` بلا FK عمدًا (مخطط staging خاص) |

## 5) قاموس البيانات (70 جدولًا: 67 في `public` + 3 في `staging`، و3 Views)

### الهوية والصلاحيات
| الجدول | الغرض / أهم الأعمدة |
|---|---|
| `profiles` | ملف مستخدم Auth: `display_name, department, is_active, expires_at` — بلا كلمة مرور |
| `roles` / `permissions` | كتالوج الأدوار والصلاحيات (`content.write`, `data.write`, `filters.write`, `identity.manage`, `import.manage`, `audit.read`, `publish`, `admin.all`) |
| `profile_roles` / `role_permissions` | منح الأدوار والصلاحيات |
| `profile_permissions` | تجاوز فردي `allow/deny` فوق الأدوار |

### مرجعيات وتصنيفات
| الجدول | الغرض |
|---|---|
| `data_sources` | مصادر البيانات (`source_id`: naama, hotjar, lucidya, complaints, ratings, surveys, dxp_cdc, nafath…) |
| `reporting_periods` | فترات القياس (`period_id`, من/إلى، `grain`, فترة حالية واحدة) |
| `service_categories` / `service_main_classes` / `service_sub_classes` | تصنيف الخدمات الثلاثي |
| `services` | الخدمات (`service_id`, أسماء، تصنيفات، مصدر، `external_ref`, حالة، تاريخ إتاحة) |
| `channels` / `request_statuses` | قنوات التقديم وحالات الطلب |
| `beneficiary_categories` / `residency_types` / `gender_types` / `special_groups` / `age_groups` / `nationalities` | أبعاد المستفيدين والديموغرافيا؛ `special_groups` بأعلام `is_senior/is_pwd/is_waqar` لوقار |
| `delegation_statuses` / `delegation_types` | حالات وأنواع التفويض |
| `license_types` / `license_sectors` | أنواع التراخيص وقطاعاتها |
| `geo_locations` / `tech_items` | دول/مدن هوت جار؛ أجهزة/أنظمة/متصفحات (`kind`) |
| `return_rejection_reasons` / `problem_fields` / `complaint_causes` | أسباب الإرجاع/الرفض (`kind`) والحقول المسببة ومسببات الشكاوى؛ `service_id` فارغ = عام، معبأ = الأهم لخدمة |
| `lucidya_topics` / `surveys` | اهتمامات لوسيديا؛ الاستبيانات وحالتها |
| `integrations` | حصر التكاملات (`external/internal/tools`, حالة `candidate…`, طريقة مزامنة، مصدر) |
| `under_analysis_services` | خدمات تحت التحليل (مرحلة، `progress_pct`) |

### فلاتر ومحتوى وعرض
| الجدول | الغرض |
|---|---|
| `filters` / `filter_options` | 11 فلترًا + مخصصة؛ خيارات بأوزان `weight` وخيار أب للمتسلسل |
| `content_sections` / `section_data_sources` | الأقسام الستة + صفحة التكاملات ومصادر كل قسم |
| `dashboard_fields` | الحقول/البطاقات الـ49 (`field_id`, قسم، نوع، وحدة، تعريف معتمد) |
| `field_data_sources` / `field_filter_applicability` | مصادر كل حقل وتوافقه مع كل فلتر |
| `content_cards` / `content_items` / `content_blocks` | بطاقات وعناصرها الديناميكية وكتل الهيدر/البانر/الفوتر/الدخول |
| `ui_texts` | نصوص الواجهة (`text_key` + `locale`) |
| `theme_settings` | هوية/ثيم/لغة/تصدير (عرض فقط، مفاتيح الأسرار مرفوضة بقيد) |
| `platform_params` | ثوابت المنصة والمؤشرات (`PLATFORM_PARAMS`) بقيم مكتوبة النوع |
| `table_column_definitions` | أعمدة الجدول التفصيلي (ترتيب/إخفاء/تنسيق) |
| `content_snapshots` | لقطات إعدادات v5: مسودة/منشورة/نسخة احتياطية (بلا بيانات اعتماد) |

### حقائق قياس (كلها بفترة ومصدر و`is_demo`)
| الجدول | الغرض |
|---|---|
| `kpi_facts` | قيم المؤشرات الرئيسة لكل فترة/حقل |
| `service_period_metrics` | مقاييس كل خدمة×فترة: طلبات بحالاتها، زيارات، ارتداد، مستفيدون طلبوا/زاروا، تفضيلات، بحث، زمن إنجاز، تقييم، شكاوى، لوسيديا |
| `request_facts` | طلبات مقطعة بأي أبعاد: خدمة/قناة/حالة/فئة مستفيد/إقامة/جنس/خاصة-وقار/عمر/جنسية |
| `request_trend_points` | الاتجاه الشهري (عدد و/أو عامل اتجاه) |
| `beneficiary_facts` | مسجلون وحاملو وقار بالأبعاد الديموغرافية |
| `delegation_facts` / `license_facts` | تفويضات بحالة/نوع؛ تراخيص بنوع/قطاع/خدمة |
| `return_rejection_facts` / `problem_field_facts` | تكرار أسباب الإرجاع/الرفض والحقول المسببة لكل خدمة |
| `hotjar_geo_facts` / `hotjar_tech_facts` | زيارات/ارتداد/نسبة بالجغرافيا والتقنيات والقناة |
| `hotjar_journeys` / `hotjar_journey_steps` | رحلات مكتملة/غير مكتملة وخطواتها وزمنها ونقطة التوقف |
| `lucidya_facts` | منشورات إيجابية/سلبية وتفاعلات واهتمامات بالخدمة/الموضوع |
| `complaint_facts` / `rating_facts` / `survey_facts` | شكاوى بمسبب وSLA؛ تقييم من 5 وتوزيعه؛ تفاعلات استبيانات |
| `source_sync_runs` | تشغيلات مزامنة المصادر/التكاملات وحالتها |

### استيراد وتدقيق
| الجدول | الغرض |
|---|---|
| `staging.import_batches` | دفعات استيراد Excel/CSV: ملف وبصمته، هدف، حالة، عدّادات صفوف |
| `staging.raw_import_rows` | الصفوف الخام كما هي (`payload` JSONB) وحالة تحققها |
| `staging.import_errors` | أخطاء/تحذيرات لكل صف وعمود برمز ووصف عربي/إنجليزي |
| `public.audit_log` | تدقيق: فاعل، فعل، كيان، قبل/بعد، دفعة؛ قراءة بـ`audit.read` فقط |

Views: `published_services`، `service_metrics_current`، `request_status_totals`
(كلها `security_invoker` فتخضع لRLS المستدعي).

## 6) مقابلة المفاتيح مع اللوحة وExcel

| في `index.html` (v5) | في القاعدة/Excel |
|---|---|
| `SERVICES[].id` | `services.service_id` (نفس القيمة: `apiary_ind`…) |
| `svcCat / mainClass / subClass` | `category_id / main_class_id / sub_class_id` (نفس قيم الخيارات) |
| فلاتر `benCat, svcCat, mainClass, subClass, ageGroup` | `filter_id`: `ben_cat, svc_cat, main_class, sub_class, age` |
| بقية الفلاتر `date, residency, gender, special, status, channel` | نفسها |
| `FILTER_OPTS[filter][].id / w` | `filter_options.option_id / weight` |
| `FILTER_APPLICABILITY` مفاتيحه | `dashboard_fields.field_id` (نفسها، 49) |
| `DEFAULT_DATA_SOURCES[].id` | `data_sources.source_id` (نفسها) |
| `PLATFORM_PARAMS` مفاتيح camelCase | `platform_params.param_id` بصيغة snake_case |
| أعمدة الجدول `sRequests…` | `table_column_definitions.column_id` بصيغة snake_case |

قالب Excel مقترح: ورقة لكل جدول حقيقة/مرجعي، أعمدة المفاتيح أولًا بنفس أسماء الأعمدة،
صف واحد لكل (فترة × أبعاد)، وعمود `source_id` إلزامي. الاستيراد يتحقق من وجود
`service_id/filter_id/option_id/source_id/field_id` في المرجعيات قبل التحميل.

## 7) RLS والصلاحيات

- **قراءة عامة (`anon` و`authenticated`):** الصفوف `publication_status='published'`
  وغير المخفية فقط، في المرجعيات والمحتوى والحقائق.
- **كتابة:** مستخدم مسجل بصلاحية صريحة حسب المنطقة:
  محتوى/عرض `content.write`، بيانات/حقائق `data.write`، فلاتر/توافق `filters.write`،
  هوية `identity.manage`، تدقيق قراءة فقط `audit.read`.
  دالة `has_permission()` (SECURITY DEFINER) تحسب المنح من الأدوار والتجاوزات،
  و`deny` يتغلب، ودور `super_admin` يمنح الكل.
- **`service_role`** يتجاوز RLS بطبيعته: للخادم/الاستيراد فقط، ومفتاحه سر خادمي.
- **`staging.*` خاص تمامًا:** RLS مفعّل، بلا سياسات، وبلا أي منح لـ`anon/authenticated`،
  وغير مكشوف عبر PostgREST افتراضيًا. الوصول عبر `service_role` أو SQL مباشر أو RPC مُعرّفة بعناية.
- `profiles`: المستخدم يقرأ/يعدّل ملفه فقط؛ الإدارة بـ`identity.manage`.
  `content_snapshots` و`source_sync_runs` و`audit_log` ليست عامة أبدًا.
- تريغرات: `updated_at` على كل جدول يحمله، وتدقيق صفّي على جداول التحرير اليدوي
  (خدمات، فلاتر، محتوى، إعدادات، هوية…). تحميل الحقائق بالجملة يُدقَّق على مستوى
  الدفعة لا الصف حتى لا يغرق السجل.

## 8) الاستيراد والتدقيق (Excel/CSV → نشر)

1. أنشئ `staging.import_batches` (مصدر، فترة، اسم ملف وبصمة SHA-256، جدول هدف).
2. حمّل الصفوف الخام إلى `staging.raw_import_rows.payload` كما هي.
3. تحقق: مفاتيح موجودة، أعداد غير سالبة، نسب 0–1/0–100، حالات ضمن القوائم،
   مجموع حالات الطلب لا يتجاوز الإجمالي. كل مشكلة صف في `staging.import_errors`
   برمز مثل `unknown_service_id` ووصف عربي/إنجليزي، وحدّث عدّادات الدفعة.
4. عند نجاح التحقق: upsert إلى جداول `public` بحالة `draft` و`is_demo=false`
   عبر `service_role`، واكتب صف `audit_log` واحدًا للدفعة (`action='import'`).
5. راجع ثم انشر (`publication_status='published'`) بصلاحية `publish`؛
   ما قبل النشر لا يراه الجمهور بفضل RLS.

## 9) خطوات Supabase ثم Vercel

1. أنشئ مشروع Supabase (PostgreSQL 15+). من **SQL Editor** شغّل `database/schema.sql`
   كاملًا، ثم `database/seed.sql` (بيانات demo للتجربة فقط).
2. من **Authentication** أنشئ أول مستخدم أدمن (بريد/كلمة مرور عند Supabase فقط).
3. امنحه الدور من SQL Editor (استبدل البريد):
   ```sql
   insert into public.profiles (id, display_name)
   select id, 'المدير العام' from auth.users where email = 'admin@example.com'
   on conflict (id) do nothing;
   insert into public.profile_roles (profile_id, role_id)
   select id, 'super_admin' from auth.users where email = 'admin@example.com'
   on conflict do nothing;
   ```
4. لا تكشف مخطط `staging` في إعدادات API (Data API → Exposed schemas: `public` فقط).
5. في Vercel أضف متغيرات البيئة:
   - `NEXT_PUBLIC_SUPABASE_URL` و`NEXT_PUBLIC_SUPABASE_ANON_KEY` (آمنة للمتصفح مع RLS).
   - `SUPABASE_SERVICE_ROLE_KEY` **للخادم فقط** (بدون `NEXT_PUBLIC_`)،
     ولا تضعه في `index.html` ولا في إعدادات الأدمن ولا في Git.
6. الواجهة تقرأ المنشور بمفتاح anon، وتحرير الأدمن يتم بجلسة Supabase Auth
   (صلاحيات RLS)، والاستيراد الثقيل عبر Vercel Function تستخدم `service_role`.
7. قبل الإنتاج: احذف بيانات demo (§11)، وفعّل النسخ الاحتياطي وPoint-in-Time Recovery
   حسب خطة Supabase، وراجع سياسات RLS بمستخدم بلا صلاحيات.

على PostgreSQL عادي (بلا Supabase) تحتاج أولًا أدوار `anon/authenticated/service_role`
ومخطط `auth` فيه `auth.users(id uuid)` ودالة `auth.uid()`؛ المخطط لا ينشئها عمدًا.

## 10) التحقق المنفذ وحدوده

- لا يتوفر `psql/postgres` على الجهاز، فثُبّتت أدوات مؤقتة خارج المشروع (`/tmp`):
  محلل `pglast` (نحو PostgreSQL الحقيقي) وPostgreSQL 16.2 مضمّن (`pgserver`).
- `pglast`: نجاح تحليل `schema.sql` (146 عبارة) و`seed.sql` (60 عبارة).
  كشف ذلك خطأ `PRIMARY KEY NULLS NOT DISTINCT` فصُحح إلى `UNIQUE NULLS NOT DISTINCT`.
- تنفيذ فعلي على PostgreSQL 16.2 مع stub لـ`auth.users/auth.uid()` والأدوار الثلاثة:
  نُفّذ `schema.sql` ثم `seed.sql` **مرتين** (إثبات idempotency)، فنتج 70 جدولًا
  و134 سياسة RLS و84 تريغرًا؛ وتحققت أعداد: 12 خدمة، 49 حقلًا، 539 صف توافق
  (49×11)، 57 خيار فلتر، 17 تكاملًا، 10 رحلات هوت جار و35 خطوة.
- اختبار RLS فعلي: `anon` يرى 12 خدمة منشورة ولا يرى مسودة ولا يستطيع قراءة `staging`؛
  أدمن `super_admin` يرى المسودة ويعدّل ويُسجَّل في `audit_log`؛
  مستخدم مسجل بلا صلاحيات لا يرى المسودة وتعديله يؤثر في 0 صف.
- **حدود:** لم يُختبر على مشروع Supabase حي (لا حساب/مفاتيح هنا)، ولا أداء على حجم
  إنتاجي، ولا واجهة اللوحة موصولة بالقاعدة بعد — هذا تصميم وseed فقط.
  ملف CSV المرجعي تالف الترميز (العربية `?`) ونص PDF المستخرج معكوس الاتجاه،
  فاعتُمد `index.html` و`README.md` مصدرًا أساسيًا للمتطلبات.

## 11) تنظيف بيانات demo قبل الإنتاج

```sql
-- بعد تحميل بيانات حقيقية والتحقق منها، احذف المزروع التجريبي (أمثلة؛ راجع كل جدول):
delete from public.kpi_facts where is_demo;
delete from public.service_period_metrics where is_demo;
delete from public.request_facts where is_demo;
-- ... وبقية جداول الحقائق، ثم الخدمات/المرجعيات التجريبية إن لم تُستبدل ببيانات معتمدة.
update public.reporting_periods set is_current = false where is_demo;
```

## 12) أسئلة تعريف مفتوحة (من ملاحظات توافق الفلاتر نفسها)

قبل التحميل الحقيقي يلزم حسمها وتوثيقها في `dashboard_fields.definition_ar/en`:

- المستفيدون المسجلون: إجمالي تراكمي حتى نهاية الفترة أم مسجلون جدد خلالها؟
- كبار السن/ذوو الإعاقة ووقار: إجمالي الفئة أم من طلب خدمة خلال الفترة؟
- الزوار (هوت جار): أبعاد المستفيد مشروطة بربط الجلسة بهوية موثقة؛ الزائر المجهول بلا صفات.
- التفويضات: حالة الطلب ليست حالة التفويض؛ نطاق الخدمة وقناة إنشاء التفويض يحتاجان تعريف مصدر.
- عدد الخدمات بالتاريخ: وفق تاريخ إتاحة كل خدمة (`services.launched_on`) من المصدر.
- إجمالي التراخيص الحقيقي غير موجود في اللوحة الحالية (نسب فقط) فلم يُزرع له KPI.
- نصوص الواجهة الكاملة (i18n) لم تُزرع في `ui_texts`؛ تُرحَّل عند وصل الواجهة بالقاعدة.
