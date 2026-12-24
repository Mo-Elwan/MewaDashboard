// Smoke + logic tests for the single-file dashboard. No dependencies.
// Run: node tests/smoke.test.mjs
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const html = readFileSync(join(root, 'index.html'), 'utf8');

let passed = 0;
function check(name, fn) {
  fn();
  passed++;
  console.log('ok -', name);
}

// 1) Inline JavaScript parses.
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
check('inline script exists and parses', () => {
  assert.ok(scripts.length >= 1, 'expected an inline <script>');
  new vm.Script(scripts[scripts.length - 1]);
});

// 2) Offline guarantee: no external http(s) resources.
check('no external resources (offline single file)', () => {
  const external = [...html.matchAll(/(?:src|href)="https?:\/\/[^"]+"/g)];
  assert.equal(external.length, 0, 'external refs: ' + external.map(e => e[0]).join(', '));
});

// 3) The 11 filters and 49 applicability fields are present.
check('11 filter definitions', () => {
  const defs = html.match(/let FILTER_DEFS = \[([\s\S]*?)\];/)[1];
  assert.equal((defs.match(/key:'/g) || []).length, 11);
});
check('49 filter-applicability fields', () => {
  const fa = html.match(/const FILTER_APPLICABILITY = \{([\s\S]*?)\n    \};/)[1];
  assert.equal((fa.match(/: faField\(/g) || []).length, 49);
});
check('filter controls present in markup', () => {
  for (const id of ['fDateFrom','fDateTo','fBenCat','fResidency','fGender','fSpecial','fAgeGroup','fSvcCat','fMainClass','fSubClass','fStatus','fChannel']) {
    assert.ok(html.includes(`id="${id}"`), 'missing #' + id);
  }
});
check('filter applicability visibility is OFF by default until explicitly enabled', () => {
  assert.ok(html.includes('<body class="hide-filter-compat">'), 'badges must start hidden');
  assert.ok(html.includes('<input type="checkbox" id="faVisibilityToggle" onchange="setFilterApplicabilityVisible(this.checked, true)">'),
    'toggle must start unchecked and persist only manual changes');
  assert.ok(!html.includes('id="faVisibilityToggle" checked'), 'toggle must not be checked by default');
  assert.ok(html.includes("const FA_VISIBILITY_PREF_KEY = 'naamaDxpShowFilterApplicabilityV2';"),
    'a versioned preference key must ignore the old auto-written ON value');
  assert.ok(html.includes("return localStorage.getItem(FA_VISIBILITY_PREF_KEY) === '1';"),
    'only an explicitly saved ON choice may show applicability guidance');
  assert.ok(!html.includes("getItem('naamaDxpShowFilterApplicability') !== '0'"),
    'the old default-ON preference read must not remain');
  assert.ok(html.includes('function setFilterApplicabilityVisible(visible, persist)'));
  assert.ok(html.includes('if (persist) {'), 'initialisation/rendering must not write a preference');
  assert.ok(html.includes('setFilterApplicabilityVisible(getFilterApplicabilityVisiblePref());'),
    'branding/import rendering must honour the explicit preference or the OFF default');
});

// 4) Pure config-safety logic extracted from the page itself.
const pure = html.match(/\/\*__CONFIG_SAFETY_PURE_START__\*\/([\s\S]*?)\/\*__CONFIG_SAFETY_PURE_END__\*\//)[1];
const ctx = {};
vm.createContext(ctx);
vm.runInContext(pure + '\nthis.validateAdminConfigImport = validateAdminConfigImport; this.stripAdminCredentials = stripAdminCredentials;', ctx);

check('valid config import is accepted', () => {
  const r = ctx.validateAdminConfigImport({ version: 3, sections: [{ id: 'sec-overview' }], users: [{ username: 'admin', role: 'super_admin', tabs: ['data'] }], filterOverrides: { kpi_total_services: { applies: ['svcCat'], conditional: ['date'], sources: ['naama'], noteAr: 'ملاحظة' } } });
  assert.equal(r.ok, true, JSON.stringify(r.errors));
});
check('non-object import is rejected', () => {
  assert.equal(ctx.validateAdminConfigImport([1, 2, 3]).ok, false);
  assert.equal(ctx.validateAdminConfigImport('nope').ok, false);
  assert.equal(ctx.validateAdminConfigImport(null).ok, false);
});
check('prototype-pollution keys are rejected', () => {
  const evil = JSON.parse('{"version":3,"__proto__":{"polluted":true}}');
  assert.equal(ctx.validateAdminConfigImport(evil).ok, false);
  assert.equal({}.polluted, undefined);
});
check('unsafe markup in values is rejected', () => {
  assert.equal(ctx.validateAdminConfigImport({ version: 3, branding: { appTitleAr: '<script>alert(1)</script>' } }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 3, branding: { appTitleAr: 'x" onerror="alert(1)' } }).ok, false);
});
check('invalid roles/tabs/filter modes are rejected', () => {
  assert.equal(ctx.validateAdminConfigImport({ users: [{ username: 'a', role: 'root' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ users: [{ username: 'a', tabs: ['secret'] }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ filterOverrides: { f: { gender: 'maybe' } } }).ok, false);
});
check('duplicate usernames are rejected', () => {
  assert.equal(ctx.validateAdminConfigImport({ users: [{ username: 'Admin' }, { username: 'admin' }] }).ok, false);
});
check('non-HTTPS backend endpoint is rejected', () => {
  assert.equal(ctx.validateAdminConfigImport({ backend: { enabled: true, endpoint: 'http://example.com/api' } }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ backend: { enabled: true, endpoint: '/api/dashboard-config' } }).ok, true);
});
check('export stripping removes every password', () => {
  const stripped = ctx.stripAdminCredentials({ adminPassword: 'x', users: [{ username: 'admin', password: 'y' }], branding: {} });
  assert.equal(stripped.adminPassword, undefined);
  assert.equal(stripped.users[0].password, undefined);
  assert.equal(stripped.credentialsStripped, true);
  assert.ok(!JSON.stringify(stripped).includes('"password"'));
});

// 5) Safety wiring is present in the page.
check('backup/undo/backend wiring present', () => {
  for (const token of ['pushAdminSnapshot', 'adminUndoLastChange', 'validateAdminConfigImport', 'stripAdminCredentials', 'syncAdminConfigToBackend', 'syncAdminConfigFromBackend']) {
    assert.ok(html.includes(token), 'missing ' + token);
  }
});



check('quick edit wiring present', () => {
  for (const token of ['adminQuickHome','qeSearchInput','qeOpenItem','qeSaveDraft','qePublishDraft','qe-context-edit','ADMIN_QUICK_DRAFT_KEY','buildAdminQuickHome']) {
    assert.ok(html.includes(token), 'missing ' + token);
  }
});
check('quick edit is the default admin tab and advanced tabs remain', () => {
  assert.ok(html.includes("let currentAdminTab = 'quick'"));
  for (const tab of ['quick','structure','data','filters','settings']) assert.ok(html.includes(`data-admin-tab="${tab}"`), 'missing tab ' + tab);
});


check('config v4 dynamic content import is accepted', () => {
  const r = ctx.validateAdminConfigImport({
    version: 4,
    textOverrides: { exportBtn: { ar: 'تصدير', en: 'Export' } },
    tableColumns: [{ id: 'col_x', ar: 'عمود', en: 'Column', field: 'sRequests', format: 'num', hidden: false }],
    customSections: [{ id: 'custom_sec_1', ar: 'قسم جديد', en: 'New Section' }],
    surveys: [{ ar: 'استبيان', interactions: 20 }],
    integrations: { external: [{ ar: 'جهة' }] },
    filterOpts: { gender: [{ id: 'all', ar: 'الكل' }] }
  });
  assert.equal(r.ok, true, JSON.stringify(r.errors));
});
check('old config v3 import remains accepted (migration path)', () => {
  assert.equal(ctx.validateAdminConfigImport({ version: 3, sections: [{ id: 'sec-overview' }] }).ok, true);
});
check('unsupported config version and invalid dynamic fields are rejected', () => {
  assert.equal(ctx.validateAdminConfigImport({ version: 6 }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 4, tableColumns: [{ field: 'sRequests', format: 'sparkline' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 4, tableColumns: [{ ar: 'بدون حقل' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 4, textOverrides: { exportBtn: 'نص' } }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 4, textOverrides: { exportBtn: { ar: 5 } } }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 4, customSections: [{ ar: 'بدون معرّف' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 4, addedServices: [{ ar: 'بدون معرّف' }] }).ok, false);
});
check('dynamic content editor wiring present', () => {
  for (const token of [
    'محتوى البطاقة وقيمها', 'qeContentHtml', 'qeBuildContentCollections', 'qePublishContent',
    'qeContentAction', 'qeContentUpdate', 'qeHotjarStepAction', 'qeInnerSearchItems',
    'qeAddSection', 'qeAddCustomCard', 'qeDeleteCurrentItem', 'textOverrides',
    'tableColumns', 'customSections', 'visibleTableColumns', 'qeTextsCollection',
    'qeTableColumnsCollection', 'qeFilterOptsCollection', 'qeIntegrationsCollection'
  ]) {
    assert.ok(html.includes(token), 'missing ' + token);
  }
});
check('every card maps to dynamic inner content', () => {
  for (const cardId of [
    'ben_categories_waqar','residency_gender_age','nationality','delegation_status','delegation_type',
    'license_type','trend','channels','request_status','top_requested','least_requested','most_favorited',
    'most_searched','requests_by_beneficiary_type','return_rejection_reasons','problem_fields','detailed_table',
    'visits_bounce','geo','tech_stack','fast_services','slow_services','hotjar_funnel','lucidya',
    'complaints','ratings','surveys','under_analysis','integrations_overview','int_external','int_internal','int_tools'
  ]) {
    assert.ok(html.includes(`case '${cardId}':`) || html.includes(`'${cardId}'`), 'no content mapping for ' + cardId);
  }
});
check('hidden items are excluded from rendering and compute', () => {
  for (const token of ['if (svc.hidden) return false', 'filter(c => !c.hidden)', 'visibleTableColumns()', '!o.hidden || o.id === \'all\'']) {
    assert.ok(html.includes(token), 'missing hidden handling ' + token);
  }
});
check('hotjar journey editor covers metrics, challenge and steps', () => {
  for (const token of ['hotjarCompleted', 'hotjarIncomplete', 'challengeStep', 'dropoffPoint', 'detailAr', 'labels.', 'isChallenge', 'المؤشرات الأربعة']) {
    assert.ok(html.includes(token), 'missing hotjar token ' + token);
  }
});



check('config v5 editability import is accepted', () => {
  const r = ctx.validateAdminConfigImport({
    version: 5,
    branding: { logoDataUrl: 'data:image/png;base64,iVBORw0KGgo=', theme: { primary: '#123456', fontFamily: 'Plex' }, showHeader: true },
    customFilters: [{ id: 'region', ar: 'المنطقة', en: 'Region', options: [{ id: 'riyadh', ar: 'الرياض', en: 'Riyadh', w: 0.4 }] }],
    filterControls: [{ id: 'date', ar: 'الفترة', en: 'Period', fromAr: 'من', toAr: 'إلى' }],
    editableBlocks: [{ placement: 'footer', ar: 'رابط', en: 'Link', linkUrl: 'https://example.com' }],
    literalTexts: { 'حفظ': { ar: 'حفظ الآن', en: 'Save now' } },
    integrationsPage: { ar: 'التكاملات', hidden: false },
    adminUi: { defaultTab: 'quick', tabOrder: ['quick','data'], hiddenTabs: [] },
    auditLog: [{ at: '2026-01-01T00:00:00Z', user: 'admin', action: 'publish', detail: 'x' }],
    users: [{ username: 'limited1', role: 'limited', tabs: ['data'], actions: ['export'], quickAccess: false }]
  });
  assert.equal(r.ok, true, JSON.stringify(r.errors));
});
check('invalid v5 structures are rejected', () => {
  assert.equal(ctx.validateAdminConfigImport({ version: 5, customFilters: [{ ar: 'بدون معرف' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, customFilters: [{ id: 'x', options: 'no' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, filterControls: [{ ar: 'بدون معرف' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, users: [{ username: 'a', actions: ['root'] }] }).ok, false);
});
check('branding theme blocks and custom filters wiring present', () => {
  for (const token of [
    'applyThemeAndBranding','renderEditableBlocks','applyLoginBranding','applyLiteralTexts','collectLiteralTextCatalog',
    'renderCustomFilterControls','applyFilterControls','rebuildFilterDefs','customMult','data-custom-filter-select',
    '__branding','__theme','__login','__languageExport','__adminUi','__audit','__literalTexts',
    'qeCustomFiltersCollection','qeFilterControlsCollection','qeBlocksCollection','qeLiteralTextsCollection',
    'data-qe-target','qe-target-edit','integrationsPage','sourceManual','navAr'
  ]) assert.ok(html.includes(token), 'missing ' + token);
});
check('permissions audit backups backend gates present', () => {
  for (const token of [
    'canAdminAction','recordAudit','adminToggleUserAction','adminToggleUserQuick','adminDuplicateUser',
    'adminRestoreSnapshot','adminDeleteSnapshot','adminRenameSnapshot','testBackendConnection','backendFetch',
    'autoFetch','autoPush','sessionTimeoutMinutes','maxLoginAttempts','passwordMinLength','lastLoginAt'
  ]) assert.ok(html.includes(token), 'missing ' + token);
});
check('backups audit and admin tab order are super-admin only by role', () => {
  for (const token of [
    "const SUPER_ADMIN_ONLY_QE_IDS = ['__audit', '__adminUi']",
    "gate('btnAdminSnapshot', isSuper);",
    'const backupsCardHtml = isSuper ? `',
    'function pushAdminSnapshot(reason) {\n      if (!isCurrentUserSuperAdmin()) return false;',
    "if (['backups','audit','adminUi'].includes(target) && !isCurrentUserSuperAdmin())",
    'if (isSuperAdminOnlyQeId(id) && !isCurrentUserSuperAdmin())',
    "if (['adminUiSettings','adminTabs','auditLog'].includes(col.target?.type) && !isCurrentUserSuperAdmin()) return;",
    'imported.adminUi = JSON.parse(JSON.stringify(current.adminUi || {}));',
    'imported.auditLog = JSON.parse(JSON.stringify(current.auditLog || []));'
  ]) assert.ok(html.includes(token), 'missing super-only guard ' + token);
  assert.ok(!html.includes("gate('btnAdminSnapshot', isSuper || canAdminAction('audit'))"), 'audit permission must not reveal snapshot button');
  for (const fn of ['adminSaveSnapshot','adminRestoreSnapshot','adminDeleteSnapshot','adminRenameSnapshot','adminUndoLastChange']) {
    assert.ok(html.includes('function ' + fn), 'missing ' + fn);
  }
});
check('no hard-coded filter applicability text table remains', () => {
  assert.ok(!html.includes('const FA_TEXT'), 'FA_TEXT should be I18N-driven');
  for (const key of ['faBadge','faTitle','faSummary','loginTitle','sourceInfoPrefix']) assert.ok(html.includes(key + ':'), 'missing i18n ' + key);
});


// 6) Excel import/export pure core (reader/writer, validation, merge/replace).
import { deflateRawSync } from 'node:zlib';
const excelPure = html.match(/\/\*__EXCEL_PURE_START__\*\/([\s\S]*?)\/\*__EXCEL_PURE_END__\*\//)[1];
const xctx = { console, TextEncoder, TextDecoder, Blob, DecompressionStream };
vm.createContext(xctx);
vm.runInContext(excelPure + `
this.__xl = { XLSX_SPEC, XLSX_LIMITS, XLSX_DATASET_KEYS, xlsxWriteWorkbook, xlsxReadWorkbook, excelEmptySnapshot,
  excelSnapshotToSheets, excelSnapshotToXlsx, excelParseWorkbook, excelApplyImport, excelDiffSnapshots,
  excelSnapshotToConfigPatch, xlZipStore, xlZipRead, xlCrc32 };`, xctx);
const XL = xctx.__xl;
let asyncPassed = 0;
async function checkAsync(name, fn) { await fn(); asyncPassed++; console.log('ok -', name); }
const xlClone = v => JSON.parse(JSON.stringify(v));
function xlSampleSnapshot() {
  const s = XL.excelEmptySnapshot();
  s.platformParams = { baseTotalServices: 463, defaultDateFrom: '2026-01-01', defaultDateTo: '2026-09-01', defaultFunnelServiceId: 'svc1', visitorMultiplier: 1.18 };
  const svc = (id, ar, en) => ({ id, ar, en, svcCat: 'agriculture', mainClass: 'licenses', subClass: 'operational',
    completed: 10, in_progress: 2, returned: 1, rejected: 1, draft: 1, requests: 15, visits: 100, reqBen: 50, visBen: 80,
    bounceRate: 12.5, favorites: 3, searches: 9, avgSec: 30, totalHours: 2, rating: 4.5, complaints: 1,
    lucidyaPos: 5, lucidyaNeg: 1, lucidyaInt: 20, speedGroup: 'fast', speedGroupMode: 'auto', customRequests: '',
    icon: '', color: '#1b8354', linkUrl: '',
    returnReason: { ar: 'نقص', en: 'Missing', count: 1 }, rejectionReason: { ar: 'رفض', en: 'Rejected', count: 1 },
    problemField: { ar: 'حقل', en: 'Field', customCount: '' }, complaintCause: { ar: 'تأخر', en: 'Delay' },
    hotjarCompleted: { totalText: { ar: '30 ثانية', en: '30 sec' }, beneficiaries: 10, completedCount: 8, usageCount: 12, requestsCount: 9,
      steps: [{ ar: 'بداية', en: 'Start', sec: 5 }, { ar: 'نهاية', en: 'End', sec: 25 }] },
    hotjarIncomplete: { totalText: { ar: 'دقيقتان', en: '2 min' }, challengeStep: { ar: 'بيانات', en: 'Data' },
      dropoffPoint: { ar: 'مرفقات', en: 'Upload' }, beneficiaries: 4, incompleteCount: 3, usageCount: 6, requestsCount: 2,
      detailAr: '', detailEn: '',
      steps: [{ ar: 'بداية', en: 'Start', sec: 5 }, { ar: 'بيانات (نقطة التحدي)', en: 'Data (Challenge)', sec: 60, isChallenge: true }] } });
  s.services = [svc('svc1', 'خدمة أولى', 'First Service'), svc('svc2', 'خدمة ثانية', 'Second Service')];
  for (const k of XL.XLSX_DATASET_KEYS) {
    if (k === 'licenseSectors') s.distributions[k] = [{ id: 'sec_agri', ar: 'زراعية', en: 'Agricultural', svcCat: 'agriculture', customVal: '' }];
    else if (k === 'requestStatusDefs') s.distributions[k] = [{ id: 'completed', ar: 'مكتمل', en: 'Completed', color: '#1b8354' }];
    else if (k === 'lucidyaInterests') s.distributions[k] = [{ ar: 'اهتمام', en: 'Interest', pct: 28 }];
    else if (k === 'residencyItems') s.distributions[k] = [{ id: 'citizen', ar: 'إجمالي المواطنين', en: 'Citizens', pct: 0.71, bg: '#f0f8f4', col: '#14573a' }];
    else if (k === 'channelsList') s.distributions[k] = [{ id: 'naama_portal', ar: 'منصة نما (الويب)', en: 'Naama Portal (Web)', filterAr: 'منصة نما', filterEn: 'Naama Portal', pct: 0.64, color: '#1b8354' }];
    else if (k === 'reqByBenGroups') s.distributions[k] = [{ id: 'citizen', ar: 'مواطن', en: 'Citizen', pct: 0.68, customCount: '', customTopSvcAr: '', customTopSvcEn: '', customTopCount: '' }];
    else s.distributions[k] = [{ id: k + '_a', ar: 'عنصر', en: 'Item', pct: 0.5, color: '#1b8354' }];
  }
  s.geo = [{ countryAr: 'السعودية', countryEn: 'Saudi Arabia', cityAr: 'الرياض', cityEn: 'Riyadh', pct: 0.34 }];
  s.tech = { devices: [{ ar: 'الجوال', en: 'Mobile', color: '#1b8354', all: 66, naama_portal: 38, naama_app: 96, tawakkalna: 98 }],
    os: [{ ar: 'iOS', en: 'iOS', color: '#14573a', all: 44, naama_portal: 24, naama_app: 58, tawakkalna: 61 }],
    browsers: [{ ar: 'Safari', en: 'Safari', color: '#1b8354', all: 43, naama_portal: 28, naama_app: 57, tawakkalna: 60 }] };
  s.surveys = [{ ar: 'استبيان', en: 'Survey', interactions: 20, statusAr: 'منشور', statusEn: 'Published' }];
  s.underAnalysis = [{ svcCat: 'agriculture', ar: 'خدمة تحت التحليل', en: 'Under', stageAr: 'تحليل', stageEn: 'Analysis', progress: 50 }];
  s.integrations = { external: [{ ar: 'نفاذ', en: 'Nafath', domainAr: 'هوية', domainEn: 'Identity', status: 'candidate', sync: 'API' }], internal: [], tools: [] };
  s.filterOpts = { benCat: [{ id: 'all', ar: 'الكل', en: 'All', w: 1 }], residency: [{ id: 'all', ar: 'الكل', en: 'All', w: 1 }],
    gender: [{ id: 'all', ar: 'الكل', en: 'All', w: 1 }], special: [{ id: 'all', ar: 'الكل', en: 'All', w: 1 }],
    ageGroup: [{ id: 'all', ar: 'الكل', en: 'All', w: 1 }, { id: '18-25', ar: '18 - 25 سنة', en: '18 - 25 yrs', w: 0.12 }],
    svcCat: [{ id: 'all', ar: 'الكل', en: 'All' }, { id: 'agriculture', ar: 'الزراعة', en: 'Agriculture' }],
    mainClass: [{ id: 'all', ar: 'الكل', en: 'All' }, { id: 'licenses', ar: 'التراخيص', en: 'Licenses' }],
    subClass: [{ id: 'all', main: 'all', ar: 'الكل', en: 'All' }, { id: 'operational', main: 'licenses', ar: 'ترخيص تشغيلي', en: 'Operational' }],
    status: [{ id: 'all', ar: 'الكل', en: 'All' }], channel: [{ id: 'all', ar: 'الكل', en: 'All', w: 1 }] };
  s.customFilters = [{ id: 'region', ar: 'المنطقة', en: 'Region', options: [{ id: 'riyadh', ar: 'الرياض', en: 'Riyadh', w: 0.4 }] }];
  s.filterCompat = { kpi_requests: { ar: 'إجمالي الطلبات', en: 'Total requests', applies: ['date', 'svcCat', 'region'], conditional: ['channel'], noteAr: 'ملاحظة', noteEn: 'Note', sources: ['naama'] } };
  s.dataSources = [{ id: 'naama', ar: 'منصة نما', en: 'Naama Platform', builtin: true }];
  s.months = [{ key: '2026-01', ar: 'يناير 2026', en: 'Jan 2026', factor: 0.92 }];
  return s;
}
function xlBases(s) {
  return { platformParams: xlClone(s.platformParams), services: xlClone(s.services), datasets: xlClone(s.distributions),
    geoLocations: xlClone(s.geo), techStack: xlClone(s.tech), surveys: xlClone(s.surveys),
    underAnalysis: xlClone(s.underAnalysis), integrations: xlClone(s.integrations), filterOpts: xlClone(s.filterOpts),
    filterCompat: xlClone(s.filterCompat), months: xlClone(s.months) };
}
function xlWorkbookFromSnapshot(s) {
  return { sheets: XL.excelSnapshotToSheets(s).map(sh => ({ name: sh.name, rows: xlClone(sh.rows) })), warnings: [] };
}
function xlSheet(wb, name) { return wb.sheets.find(sh => sh.name === name); }
function xlSetCell(wb, sheetName, key, dataRowIdx, value) {
  const sh = xlSheet(wb, sheetName);
  sh.rows[2 + dataRowIdx][sh.rows[0].indexOf(key)] = value;
}

check('excel spec has the 15 fixed sheets with snake_case row 1 and Arabic row 2', () => {
  assert.deepEqual([...XL.XLSX_SPEC.map(s => s.name)], ['تعليمات','قاموس_البيانات','مؤشرات_المنصة','الخدمات','خطوات_هوت_جار','توزيعات','جغرافيا','تقنيات','استبيانات','تحت_التحليل','تكاملات','خيارات_الفلاتر','توافق_الفلاتر','مصادر_البيانات','أشهر_الاتجاه']);
  const sheets = XL.excelSnapshotToSheets(xlSampleSnapshot());
  sheets.forEach(sh => {
    assert.ok(sh.rows[0].every(k => /^[a-z][a-z0-9_]*$/.test(k)), 'non snake_case key in ' + sh.name);
    assert.ok(sh.rows[1].some(t => /[\u0600-\u06FF]/.test(t)), 'no Arabic titles in ' + sh.name);
  });
  const steps = xlSheet({ sheets }, 'خطوات_هوت_جار');
  assert.deepEqual([...steps.rows[0].slice(0, 9)], ['service_id','path_type','step_order','name_ar','name_en','seconds','color','is_challenge','is_hidden']);
  const dist = xlSheet({ sheets }, 'توزيعات');
  assert.deepEqual([...dist.rows[0].slice(0, 9)], ['dataset_key','item_id','name_ar','name_en','value_type','value','color','sort_order','is_hidden']);
  assert.ok(dist.rows[0].some(k => k.startsWith('custom_')), 'distributions custom columns missing');
  assert.equal(xlSheet({ sheets }, 'الخدمات').rows[2].at(-1), false, 'exported rows must be is_example=FALSE');
});

await checkAsync('xlsx writer/reader round-trip is diff-clean with an empty patch', async () => {
  const sample = xlSampleSnapshot();
  const bytes = XL.excelSnapshotToXlsx(sample);
  assert.equal(bytes[0], 0x50); assert.equal(bytes[1], 0x4B); // PK zip signature
  const wb = await XL.xlsxReadWorkbook(bytes);
  assert.equal(wb.sheets.length, 15);
  const parsed = XL.excelParseWorkbook(wb, { mode: 'replace', current: sample, knownFieldIds: ['kpi_requests'] });
  assert.equal(parsed.ok, true, JSON.stringify(parsed.errors));
  const result = XL.excelApplyImport(sample, parsed.imported, 'replace', xlBases(sample));
  const diff = XL.excelDiffSnapshots(sample, result);
  assert.equal(diff.totals.added + diff.totals.modified + diff.totals.deleted, 0, JSON.stringify(diff.details));
  const patch = XL.excelSnapshotToConfigPatch(result, xlBases(sample));
  assert.deepEqual(xlClone(patch.platformParams), {});
  assert.deepEqual(xlClone(patch.serviceOverrides), {});
  assert.deepEqual(xlClone(patch.addedServices), []);
  assert.deepEqual(xlClone(patch.deletedServiceIds), []);
  assert.deepEqual([...Object.keys(patch.datasetsSet)], []);
  assert.equal(patch.surveys, null); assert.equal(patch.filterOpts, null);
});

await checkAsync('reader handles deflated (Excel-produced) entries', async () => {
  const bytes = XL.excelSnapshotToXlsx(xlSampleSnapshot());
  const { entries, extract } = await XL.xlZipRead(bytes);
  // Rebuild the archive with deflate compression like Excel does.
  const chunks = []; const central = []; let offset = 0;
  for (const entry of entries.values()) {
    const data = await extract(entry);
    const comp = new Uint8Array(deflateRawSync(data));
    const nameBytes = new TextEncoder().encode(entry.name);
    const crc = XL.xlCrc32(data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true); local.setUint16(4, 20, true); local.setUint16(6, 0x0800, true);
    local.setUint16(8, 8, true); local.setUint32(14, crc, true);
    local.setUint32(18, comp.length, true); local.setUint32(22, data.length, true);
    local.setUint16(26, nameBytes.length, true);
    chunks.push(new Uint8Array(local.buffer), nameBytes, comp);
    const cen = new DataView(new ArrayBuffer(46));
    cen.setUint32(0, 0x02014b50, true); cen.setUint16(4, 20, true); cen.setUint16(6, 20, true);
    cen.setUint16(8, 0x0800, true); cen.setUint16(10, 8, true); cen.setUint32(16, crc, true);
    cen.setUint32(20, comp.length, true); cen.setUint32(24, data.length, true);
    cen.setUint16(28, nameBytes.length, true); cen.setUint32(42, offset, true);
    central.push(new Uint8Array(cen.buffer), nameBytes);
    offset += 30 + nameBytes.length + comp.length;
  }
  const centralSize = central.reduce((a, c) => a + c.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, entries.size, true); end.setUint16(10, entries.size, true);
  end.setUint32(12, centralSize, true); end.setUint32(16, offset, true);
  const all = [...chunks, ...central, new Uint8Array(end.buffer)];
  const deflated = new Uint8Array(all.reduce((a, c) => a + c.length, 0));
  let pos = 0; all.forEach(c => { deflated.set(c, pos); pos += c.length; });
  const wb = await XL.xlsxReadWorkbook(deflated);
  assert.equal(wb.sheets.length, 15);
  assert.equal(xlSheet(wb, 'الخدمات').rows[2][0], 'svc1');
});

await checkAsync('reader supports inline strings, booleans and dates; rejects formulas/macros/traversal/oversize', async () => {
  const enc = s => new TextEncoder().encode(s);
  const minimal = sheetXml => XL.xlZipStore([
    { name: '[Content_Types].xml', data: enc('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>') },
    { name: 'xl/workbook.xml', data: enc('<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="الخدمات" sheetId="1" r:id="rId1"/></sheets></workbook>') },
    { name: 'xl/_rels/workbook.xml.rels', data: enc('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>') },
    { name: 'xl/worksheets/sheet1.xml', data: enc(sheetXml) }
  ]);
  const okWb = await XL.xlsxReadWorkbook(minimal(
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' +
    '<row r="1"><c r="A1" t="inlineStr"><is><t>service_id</t></is></c><c r="B1" t="b"><v>1</v></c><c r="C1" t="d"><v>2026-02-01</v></c><c r="D1"><v>42.5</v></c></row>' +
    '</sheetData></worksheet>'));
  assert.deepEqual([...okWb.sheets[0].rows[0]], ['service_id', true, '2026-02-01', 42.5]);
  await assert.rejects(
    XL.xlsxReadWorkbook(minimal('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="3"><c r="P3"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>')),
    err => err.errors && err.errors[0].sheet === 'الخدمات' && err.errors[0].row === 3 && /معادلة/.test(err.errors[0].message));
  await assert.rejects(
    XL.xlsxReadWorkbook(XL.xlZipStore([{ name: 'xl/vbaProject.bin', data: enc('macro') }])),
    /ماكرو/);
  await assert.rejects(
    XL.xlsxReadWorkbook(XL.xlZipStore([{ name: '../evil.xml', data: enc('<x/>') }])),
    /غير آمن/);
  await assert.rejects(
    XL.xlsxReadWorkbook(new Uint8Array(XL.XLSX_LIMITS.maxFileBytes + 1)),
    /الحد الأقصى/);
});

check('validation reports sheet/row/column for duplicates, relations, enums and unsafe text', () => {
  const sample = xlSampleSnapshot();
  const wb = xlWorkbookFromSnapshot(sample);
  xlSetCell(wb, 'الخدمات', 'service_id', 1, 'svc1'); // duplicate
  xlSetCell(wb, 'خطوات_هوت_جار', 'service_id', 0, 'ghost_service'); // broken relation
  xlSetCell(wb, 'توافق_الفلاتر', 'mode', 0, 'sometimes'); // invalid enum
  xlSetCell(wb, 'الخدمات', 'name_ar', 0, '<script>alert(1)</script>'); // unsafe markup
  xlSetCell(wb, 'توزيعات', 'value', 0, 1.7); // pct_ratio out of range (benCategories row)
  const parsed = XL.excelParseWorkbook(wb, { mode: 'replace', current: sample, knownFieldIds: ['kpi_requests'] });
  assert.equal(parsed.ok, false);
  const has = (sheet, column) => parsed.errors.some(e => e.sheet === sheet && e.column === column && e.row >= 3);
  assert.ok(has('الخدمات', 'service_id'), JSON.stringify(parsed.errors));
  assert.ok(has('خطوات_هوت_جار', 'service_id'));
  assert.ok(has('توافق_الفلاتر', 'mode'));
  assert.ok(has('الخدمات', 'name_ar'));
  assert.ok(has('توزيعات', 'value'));
});

check('missing sheets: replace requires all data sheets, merge tolerates absence', () => {
  const sample = xlSampleSnapshot();
  const wb = xlWorkbookFromSnapshot(sample);
  wb.sheets = wb.sheets.filter(sh => sh.name !== 'استبيانات');
  const replace = XL.excelParseWorkbook(wb, { mode: 'replace', current: sample, knownFieldIds: ['kpi_requests'] });
  assert.equal(replace.ok, false);
  assert.ok(replace.errors.some(e => e.sheet === 'استبيانات'));
  const merge = XL.excelParseWorkbook(wb, { mode: 'merge', current: sample, knownFieldIds: ['kpi_requests'] });
  assert.equal(merge.ok, true, JSON.stringify(merge.errors));
  const result = XL.excelApplyImport(sample, merge.imported, 'merge', xlBases(sample));
  assert.equal(result.surveys.length, 1, 'merge must keep absent-sheet data');
});

check('merge upserts without deleting absent items; replace deletes them', () => {
  const sample = xlSampleSnapshot();
  const wb = xlWorkbookFromSnapshot(sample);
  const svcSheet = xlSheet(wb, 'الخدمات');
  svcSheet.rows.splice(3, 1); // drop svc2 row
  xlSetCell(wb, 'الخدمات', 'completed', 0, 777);
  xlSetCell(wb, 'مؤشرات_المنصة', 'value', 0, 200);
  const mergeParsed = XL.excelParseWorkbook(wb, { mode: 'merge', current: sample, knownFieldIds: ['kpi_requests'] });
  assert.equal(mergeParsed.ok, true, JSON.stringify(mergeParsed.errors));
  const merged = XL.excelApplyImport(sample, mergeParsed.imported, 'merge', xlBases(sample));
  assert.deepEqual([...merged.services.map(s => s.id)], ['svc1', 'svc2']);
  assert.equal(merged.services[0].completed, 777);
  assert.equal(merged.services[0].requests, 777 + 2 + 1 + 1 + 1);
  assert.equal(merged.platformParams.baseTotalServices, 200);
  assert.equal(merged.platformParams.visitorMultiplier, 1.18, 'merge keeps absent params');
  const mergeDiff = XL.excelDiffSnapshots(sample, merged);
  assert.equal(mergeDiff.totals.deleted, 0);
  assert.ok(mergeDiff.totals.modified >= 2);

  const stepsSheet = xlSheet(wb, 'خطوات_هوت_جار');
  stepsSheet.rows = stepsSheet.rows.filter((row, i) => i < 2 || row[0] !== 'svc2');
  const replaceParsed = XL.excelParseWorkbook(wb, { mode: 'replace', current: sample, knownFieldIds: ['kpi_requests'] });
  assert.equal(replaceParsed.ok, true, JSON.stringify(replaceParsed.errors));
  const replaced = XL.excelApplyImport(sample, replaceParsed.imported, 'replace', xlBases(sample));
  assert.deepEqual([...replaced.services.map(s => s.id)], ['svc1']);
  const replaceDiff = XL.excelDiffSnapshots(sample, replaced);
  assert.ok(replaceDiff.totals.deleted >= 1, 'replace must report deleted svc2');
  const patch = XL.excelSnapshotToConfigPatch(replaced, xlBases(sample));
  assert.deepEqual(xlClone(patch.deletedServiceIds), ['svc2']);
  assert.equal(patch.platformParams.baseTotalServices, 200);
  assert.ok(patch.serviceOverrides.svc1 && patch.serviceOverrides.svc1.completed === 777);
});

check('workbook-spec.json aliases and is_example rows are honoured', () => {
  const sample = xlSampleSnapshot();
  const wb = { sheets: [
    { name: 'مؤشرات_المنصة', rows: [
      ['param_key', 'value', 'value_type', 'unit', 'description_ar', 'is_example'],
      ['مفتاح المؤشر *', 'القيمة *', 'نوع القيمة *', 'الوحدة', 'الوصف', 'مثال؟ *'],
      ['baseTotalServices', 999, 'integer', 'عدد', 'إجمالي', true],
      ['visitorMultiplier', 1.5, 'decimal', '', 'معامل', false]
    ] },
    { name: 'توزيعات', rows: [
      ['dataset_key', 'item_id', 'name_ar', 'name_en', 'value_type', 'value', 'is_example'],
      ['المجموعة *', 'المعرّف *', 'الاسم *', 'الاسم', 'النوع *', 'القيمة', 'مثال؟ *'],
      ['ben_categories', 'individuals', 'إجمالي الأفراد', 'Individuals', 'fraction', 0.7, false],
      ['channels', 'naama_portal', 'منصة نما (الويب)', 'Portal', 'fraction', 0.6, false]
    ] }
  ], warnings: [] };
  const parsed = XL.excelParseWorkbook(wb, { mode: 'merge', current: sample, knownFieldIds: [] });
  assert.equal(parsed.ok, true, JSON.stringify(parsed.errors));
  assert.ok(parsed.warnings.some(w => w.column === 'is_example'), 'example-row warning missing');
  const result = XL.excelApplyImport(sample, parsed.imported, 'merge', xlBases(sample));
  assert.equal(result.platformParams.baseTotalServices, 463, 'example row must not be imported');
  assert.equal(result.platformParams.visitorMultiplier, 1.5);
  assert.equal(result.distributions.benCategories.find(x => x.id === 'individuals').pct, 0.7);
  assert.equal(result.distributions.channelsList[0].pct, 0.6);
});

await checkAsync('real dashboard data round-trips through Excel with zero diff', async () => {
  const lines = html.split('\n');
  const find = re => lines.findIndex(l => re.test(l)) + 1;
  const segData = lines.slice(find(/const FILTER_OPTS/) - 1, find(/const TABLE_COLUMN_FIELDS/) - 1).join('\n');
  const segNorm = lines.slice(find(/const DEFAULT_REJECTION_REASONS/) - 1, find(/SERVICES\.forEach\(normalizeServiceObject\)/)).join('\n');
  const segFa = lines.slice(find(/let FILTER_DEFS/) - 1, find(/function faApplicability/) - 1).join('\n');
  const segSrc = lines.slice(find(/const DEFAULT_DATA_SOURCES/) - 1, find(/const BASE_FILTER_APPLICABILITY_SNAPSHOT/) - 1).join('\n');
  const dctx = { console, TextEncoder, TextDecoder, Blob, DecompressionStream };
  vm.createContext(dctx);
  vm.runInContext(segData + '\n' + segNorm + '\nSERVICES.forEach(normalizeServiceObject);\n' + segFa + '\n' + segSrc + `
    this.__data = { FILTER_OPTS, SERVICES, MONTHS, NATIONALITIES, DELEGATION_STATUSES, DELEGATION_TYPES, LICENSE_TYPES,
      GEO_LOCATIONS, LUCIDYA_INTERESTS, SURVEYS, UNDER_ANALYSIS, INTEGRATIONS_DATA, PLATFORM_PARAMS, BEN_CATEGORIES,
      RESIDENCY_ITEMS, LICENSE_SECTORS, CHANNELS_LIST, REQUEST_STATUS_DEFS, REQ_BY_BEN_GROUPS, TECH_STACK_DATA,
      FILTER_APPLICABILITY, DEFAULT_DATA_SOURCES };`, dctx);
  const D = dctx.__data;
  const compat = {};
  Object.entries(D.FILTER_APPLICABILITY).forEach(([id, f]) => {
    compat[id] = { ar: f.ar, en: f.en, applies: [...f.applies], conditional: [...f.conditional], noteAr: f.noteAr, noteEn: f.noteEn, sources: [] };
  });
  const snapshot = {
    platformParams: xlClone(D.PLATFORM_PARAMS), services: xlClone(D.SERVICES),
    distributions: { benCategories: xlClone(D.BEN_CATEGORIES), residencyItems: xlClone(D.RESIDENCY_ITEMS),
      nationalities: xlClone(D.NATIONALITIES), delegationStatuses: xlClone(D.DELEGATION_STATUSES),
      delegationTypes: xlClone(D.DELEGATION_TYPES), licenseTypes: xlClone(D.LICENSE_TYPES),
      licenseSectors: xlClone(D.LICENSE_SECTORS), channelsList: xlClone(D.CHANNELS_LIST),
      requestStatusDefs: xlClone(D.REQUEST_STATUS_DEFS), reqByBenGroups: xlClone(D.REQ_BY_BEN_GROUPS),
      lucidyaInterests: xlClone(D.LUCIDYA_INTERESTS) },
    geo: xlClone(D.GEO_LOCATIONS), tech: xlClone(D.TECH_STACK_DATA), surveys: xlClone(D.SURVEYS),
    underAnalysis: xlClone(D.UNDER_ANALYSIS), integrations: xlClone(D.INTEGRATIONS_DATA),
    filterOpts: xlClone(D.FILTER_OPTS), customFilters: [], filterCompat: compat,
    dataSources: xlClone(D.DEFAULT_DATA_SOURCES), months: xlClone(D.MONTHS)
  };
  const bases = { platformParams: xlClone(D.PLATFORM_PARAMS), services: xlClone(D.SERVICES),
    datasets: xlClone(snapshot.distributions), geoLocations: xlClone(D.GEO_LOCATIONS), techStack: xlClone(D.TECH_STACK_DATA),
    surveys: xlClone(D.SURVEYS), underAnalysis: xlClone(D.UNDER_ANALYSIS), integrations: xlClone(D.INTEGRATIONS_DATA),
    filterOpts: xlClone(D.FILTER_OPTS), filterCompat: xlClone(compat), months: xlClone(D.MONTHS) };
  const wb = await XL.xlsxReadWorkbook(XL.excelSnapshotToXlsx(snapshot));
  const parsed = XL.excelParseWorkbook(wb, { mode: 'replace', current: snapshot, knownFieldIds: Object.keys(compat) });
  assert.equal(parsed.ok, true, JSON.stringify(parsed.errors));
  assert.deepEqual(xlClone(parsed.warnings), []);
  const result = XL.excelApplyImport(snapshot, parsed.imported, 'replace', bases);
  const diff = XL.excelDiffSnapshots(snapshot, result);
  assert.equal(diff.totals.added + diff.totals.modified + diff.totals.deleted, 0, JSON.stringify(diff.details.slice(0, 5)));
  assert.ok(diff.totals.unchanged > 800, 'expected full dashboard coverage, got ' + diff.totals.unchanged);
});

check('excel admin UI wiring, draft/publish and RBAC gates present', () => {
  for (const token of [
    'استيراد بيانات Excel', 'buildExcelImportHtml', 'downloadExcelWorkbook', 'onExcelFileSelected',
    'excelSetMode', 'saveExcelDraft', 'publishExcelDraft', 'discardExcelDraft', 'EXCEL_DRAFT_KEY',
    'excelCanImport', 'excelCanExport', 'excelCanPublish', 'qeOpenExcel', 'استيراد/تصدير Excel',
    'before-excel-publish', 'excelCandidateConfig', 'buildExcelSnapshotFromRuntime', 'buildExcelBases'
  ]) assert.ok(html.includes(token), 'missing ' + token);
  assert.ok(html.includes("selectedDataHubNode === 'excel'"), 'data hub excel node missing');
});

check('calculation method box wiring and draft/filter refresh present', () => {
  for (const token of [
    'طريقة الحساب', 'Calculation method', 'qeCalculationMethodHtml', 'qeCalculationInfo',
    'qeCalculationContext', 'qeRefreshCalculationMethod', 'qeJumpToCalculationInput',
    'qeOpenCalculationEditor', 'القيمة التلقائية الحالية', 'القيمة الظاهرة بعد النشر',
    'الإجماليات الأساسية من Power BI بتاريخ 2026-12-24', 'data-qe-collection-index'
  ]) assert.ok(html.includes(token), 'missing calculation token ' + token);
  assert.ok((html.match(/fields \+= qeCalculationMethodHtml\(\);/g) || []).length >= 2,
    'calculation box must follow KPI and card value fields');
  assert.ok(html.includes('computeFilteredData(ctx)'), 'explanation must run the real calculation with draft inputs');
});
check('calculation formulas cover all 12 KPIs and every automatic card', () => {
  for (const kpiId of [
    'kpi_total_services','kpi_registered','kpi_visitors','kpi_requests','kpi_licenses',
    'kpi_livestock','kpi_imports','kpi_exports','kpi_clearances','kpi_delegations',
    'kpi_seniors','kpi_pwd'
  ]) assert.ok(html.includes(`case '${kpiId}':`) || html.includes(`${kpiId}:`), 'no KPI formula for ' + kpiId);
  for (const cardId of [
    'ben_categories_waqar','residency_gender_age','nationality','delegation_status','delegation_type',
    'license_type','trend','channels','request_status','top_requested','least_requested','most_favorited',
    'most_searched','requests_by_beneficiary_type','return_rejection_reasons','problem_fields','detailed_table',
    'visits_bounce','geo','tech_stack','fast_services','slow_services','hotjar_funnel','lucidya',
    'complaints','ratings','surveys','under_analysis','integrations_overview','int_external','int_internal','int_tools',
    'int_total','int_external_count','int_internal_count','int_tools_count'
  ]) assert.ok(html.includes(`case '${cardId}':`), 'no card formula for ' + cardId);
});
check('calculation context uses draft services params datasets and filter weights', () => {
  for (const token of [
    "c.target?.type === 'services'", "c.target?.type === 'platformParams'",
    "c.target?.type === 'dataset'", "c.target?.type === 'filterOpts'",
    "syncDatasetWeight('benCategories', 'benCat')", "syncFilterWeight('channel', 'channelsList')",
    'calcDetails', 'customFactors', 'delegationSampleFactor'
  ]) assert.ok(html.includes(token), 'missing draft calculation input ' + token);
});

check('Power BI totals and service definitions are fed without 186 headline', () => {
  for (const token of [
    'baseTotalServices: 463', 'baseActiveProcedures: 1436', 'baseRequests: 4303610',
    'baseRegisteredBen: 498117', 'displayedUsers: 1680932', 'distinctRequestBeneficiaries: 943609',
    'waqarTotal: 360707', 'baseSeniorsWaqar: 284724', 'basePwdUnder60Waqar: 75983',
    'baseDelegations: 46519', 'baseLicenses: 168863', 'avgRating: 4.78', 'avgSatisfactionPct: 95.69',
    'customVal: 3528186', 'customVal: 14552', 'غير مرتبط (حالة فارغة)',
    '463 خدمة رئيسية بدون إجراءات', '1,436 خدمة/إجراء نشطًا',
    'عينة تفصيلية', 'تقديري — غير مرتبط بمصدر موثق'
  ]) assert.ok(html.includes(token), 'missing Power BI token ' + token);
  assert.ok(!html.includes('baseTotalServices: 186'), '186 must not remain the main service total');
  assert.ok(!html.includes('|| 186'), '186 fallback must not remain');
  for (const removed of ['id="powerBiAggregates"', 'renderPowerBiAggregates', 'إجماليات Power BI وتعريفاتها', 'Power BI totals & definitions', 'id="adminDataStatus"', 'حالة البيانات', 'Data status']) {
    assert.ok(!html.includes(removed), 'removed display element must not remain: ' + removed);
  }
});

check('config v5 accepts announcement, defaultFilters, filterPresets, and custom chart cards', () => {
  const okRes = ctx.validateAdminConfigImport({
    version: 5,
    announcement: { enabled: true, level: 'warning', titleAr: 'تنويه', textAr: 'تحديث', expiresAt: '2026-12-31', dismissible: true },
    defaultFilters: { mainClass: 'agriculture', channel: 'naama_app' },
    filterPresets: [{ id: 'preset_1', nameAr: 'قطاع الزراعة', nameEn: 'Agriculture', filters: { mainClass: 'agriculture' } }],
    customFields: [
      { id: 'custom_1', section: 'sec-overview', cardType: 'kpi', ar: 'التزام SLA', value: '94', target: '90', targetDir: 'higher', warnRatio: 85 },
      { id: 'custom_2', section: 'sec-requests', cardType: 'bar', ar: 'رسم مخصص', rows: [{ labelAr: 'أ', value: 10 }] }
    ]
  });
  assert.equal(okRes.ok, true, JSON.stringify(okRes.errors));
  assert.equal(ctx.validateAdminConfigImport({ version: 5, announcement: { level: 'critical' } }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, announcement: { expiresAt: '31-12-2026' } }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, filterPresets: [{ nameAr: 'no-id' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, customFields: [{ id: 'c1', cardType: 'radar' }] }).ok, false);
  assert.equal(ctx.validateAdminConfigImport({ version: 5, customFields: [{ id: 'c1', targetDir: 'sideways' }] }).ok, false);
});

check('Data Health Check inspector wiring is present', () => {
  for (const token of ['runDataHealthCheck', 'buildDataHealthCheckHtml', 'adminHealthFix', 'exportDataHealthCsv', 'adminDataHealthPanel', "selectedDataHubNode === 'health'", 'checkShareList(CHANNELS_LIST,', 'selectedServiceId = f.svcId']) {
    assert.ok(html.includes(token), 'missing health check token ' + token);
  }
  assert.ok(!html.includes('checkShareList(CHANNELS,'), 'CHANNELS typo must not exist');
  assert.ok(!html.includes('selectedServiceProfileId'), 'selectedServiceProfileId typo must not exist');
});

check('Custom KPI SLA evaluator scores higher/lower targets into green, amber, and red', () => {
  const fnSrc = html.match(/function parseNumericMetric\([\s\S]*?function buildSlaHtml\(/)[0].replace(/function buildSlaHtml\($/, '');
  const sctx = {};
  vm.createContext(sctx);
  vm.runInContext(fnSrc + '\nthis.parseNumericMetric = parseNumericMetric; this.evaluateKpiTargetStatus = evaluateKpiTargetStatus;', sctx);
  assert.equal(sctx.evaluateKpiTargetStatus('94.5%', '90', 'higher', 85).status, 'green');
  assert.equal(sctx.evaluateKpiTargetStatus('82', '90', 'higher', 85).status, 'amber');
  assert.equal(sctx.evaluateKpiTargetStatus('60', '90', 'higher', 85).status, 'red');
  assert.equal(sctx.evaluateKpiTargetStatus('1.8', '2', 'lower', 85).status, 'green');
  assert.equal(sctx.evaluateKpiTargetStatus('2.2', '2', 'lower', 85).status, 'amber');
  assert.equal(sctx.evaluateKpiTargetStatus('3.5', '2', 'lower', 85).status, 'red');
  assert.equal(sctx.evaluateKpiTargetStatus('90', '', 'higher', 85), null);
});

check('Custom Chart Builder (KPI SLA, Bar, Donut, Table) wiring is present', () => {
  for (const token of ['renderCustomCardHtml', 'customCardBuilderPanel', 'adminSetCustomCardType', 'adminAddCustomCardRow', 'adminUpdateCustomCardRow', 'adminMoveCustomCardRow', 'adminDeleteCustomCardRow']) {
    assert.ok(html.includes(token), 'missing chart builder token ' + token);
  }
});

check('Official Announcement Banner, Default Filters, Presets, and Public UI Controls wiring is present', () => {
  for (const token of [
    'id="officialAnnouncementBar"', 'id="filterPresetsBar"', 'id="adminViewerControlsCard"',
    'renderOfficialAnnouncement', 'dismissOfficialAnnouncement', 'applyDefaultFiltersConfig',
    'renderFilterPresetsBar', 'applyFilterPreset', 'adminUpdateAnnouncement',
    'adminCaptureActiveDefaultFilters', 'adminAddFilterPreset', 'adminSeedSuggestedPresets',
    'filterBarDefaultOpen', 'showFilterPresets'
  ]) {
    assert.ok(html.includes(token), 'missing viewer controls token ' + token);
  }
});

console.log(`\n${passed + asyncPassed} checks passed`);
