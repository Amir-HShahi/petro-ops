# تسک‌های فاز ۹

## امیر

### A1. بستن فاز ۸
- [ ] A1.1 کامل کردن wiring و سبز شدن `tests/smoke/test_rag_flow.py`.
- [ ] A1.2 اجرای ارزیابی روی `qa.jsonl` (Recall@5، faithfulness، سوال بی‌پاسخ)، یک بار با reranker و یک بار بدون آن.
- [ ] A1.3 تعیین `RERANKER_IS_ENABLED` و تنظیم `EMBEDDING_*_SIMILARITY` و `CHUNK_MAX_TOKENS`.
- [ ] A1.4 پر کردن «Eval results» در ADR 0014 تا 0017 و نوشتن ADR 0018 و 0019.
- [ ] A1.5 کامیت، review (`ddd-reviewer` و `/code-review high`) و رفع یافته‌ها.
- [ ] A1.6 push کردن `feat/rag-core` و باز کردن PR.

### A2. تصمیم‌ها
- [ ] A2.1 تعیین محل کد IKE (پیشنهاد: context جدید `ike`) و محدود کردن لینک‌ها به داخل یک Node.
- [ ] A2.2 نوشتن ADR 0020.
- [ ] A2.3 به‌روزرسانی OQ 1، OQ 5 و AOQ 4 در `domain-model.md` و `application-services.md`.

### A3. wiring فاز ۹
- [ ] A3.1 اضافه کردن `build_executor` و `build_ike` به `bootstrap.py`.
- [ ] A3.2 mount کردن routerها و ثبت دستورهای CLI.
- [ ] A3.3 اضافه کردن متغیرهای جدید به `settings.py`، `.env.example` و `test_settings.py`.
- [ ] A3.4 نوشتن تست smoke برای این مسیر: ثبت Executor، پیشنهاد مجری، لینک دانش، ساخت خلاصه.

### A4. تولید خلاصه روابط
- [ ] A4.1 use case `SummarizeIKEGraph` (ورودی `node_id`، خروجی خلاصه با ارجاع).
- [ ] A4.2 پرامپت `prompts/ike_summary/v1.md` و ثبت در `registry.yaml`.
- [ ] A4.3 port `IKESummaryGenerator` با adapter Ollama و fake.
- [ ] A4.4 حذف لینک‌هایی که سطح محرمانگی‌شان از Node بالاتر است.
- [ ] A4.5 تست واحد، تست integration و ADR 0023.

### A5. ارزیابی
- [ ] A5.1 تست regression روی `executor_matching.jsonl` (هدف: Top-3 حداقل ۸۰٪ و ارجاع ۱۰۰٪).
- [ ] A5.2 ثبت اعداد در `evaluation-baseline.md`.
- [ ] A5.3 review نهایی هر سه شاخه.

## علی

### L1. ساختن context `executor`
- [ ] L1.1 اجرای اسکیل `new-bounded-context` برای `executor`.
- [ ] L1.2 تحویل Protocol `ExecutorReader`، DTO `ExecutorView` و fake آن به امیرحسین (روز اول).

### L2. مدل دامنه
- [ ] L2.1 aggregate `Executor` با id، owner Node، `ExecutorKind`، نقش سازمانی و availability.
- [ ] L2.2 entity `ExpertiseArea` با برچسب‌های فنی و شاهد اجباری (`ExpertiseEvidence`).
- [ ] L2.3 entity `ProjectParticipation`.
- [ ] L2.4 خطاهای دامنه و رویداد `ExecutorRegistered`.
- [ ] L2.5 تست واحد برای invariantها.

### L3. use caseهای مدیریت مجری
- [ ] L3.1 `RegisterExecutor`، با بررسی وجود Node و وجود شاهدها.
- [ ] L3.2 `AddExpertise` و `AddProjectParticipation`.
- [ ] L3.3 queryهای `get_executor` و `list_executors_by_node`.
- [ ] L3.4 `ExecutorRepository` روی Postgres و migration `0012`.
- [ ] L3.5 تست integration برای repository.

### L4. تطبیق مجری
- [ ] L4.1 سرویس دامنه `ExecutorMatcher`: امتیاز از هم‌پوشانی برچسب، شباهت embedding و سابقه Issueهای مشابه.
- [ ] L4.2 use case `ProposeExecutors`: خروجی Top-K نامزد با توضیح و ارجاع به شاهد، بدون assign. رویداد آن `ExecutorCandidatesProposed` است.
- [ ] L4.3 portهای `IssueReader` و `Embedder`.
- [ ] L4.4 تست واحد matcher برای حالت‌های بدون نامزد، امتیاز برابر و محرمانگی.

### L5. رابط‌ها
- [ ] L5.1 API: `POST /executors`، `GET /executors/{id}`، `GET /nodes/{id}/executors`، `POST /issues/{id}/executor-candidates`.
- [ ] L5.2 CLI: `offline-rag executor register|show|list|propose`.
- [ ] L5.3 fixture مجریان نمونه.
- [ ] L5.4 تب Executors در صفحه pipeline (اختیاری).
- [ ] L5.5 ADR 0021 و بخش `EXECUTOR_*` در `errors.md`.

## امیرحسین

### H1. ساختن context `ike`
- [ ] H1.1 اجرای اسکیل `new-bounded-context` برای `ike`.
- [ ] H1.2 کار با fake `ExecutorReader` تا merge شدن کد علی.

### H2. مدل دامنه روابط
- [ ] H2.1 value object `RelationType` با ۱۲ نوع رابطه spec §13.1.
- [ ] H2.2 entity `IKELink`: دو سر لینک، نوع رابطه، امتیاز یا شاهد و زمان.
- [ ] H2.3 aggregate `IKEGraph` (یکی برای هر Node) با این invariantها:
  - هر نوع رابطه فقط سرهای مجاز خودش را دارد.
  - لینک تکراری ساخته نمی‌شود.
  - رابطه‌های blocked-by و decomposes دور ندارند.
  - supports و limits از هم جدا می‌مانند.
  - دو سر لینک مال یک Node هستند.
- [ ] H2.4 رویدادهای `KnowledgeLinkedToIssue` و `ExecutorAssigned`.
- [ ] H2.5 تست واحد برای invariantها.

### H3. مقایسه مسئله و دانش
- [ ] H3.1 use case `LinkKnowledgeToIssue`.
- [ ] H3.2 use case `SuggestKnowledgeForIssue`: مقایسه Issue با ایندکس RAG. اگر نامزدی بالای آستانه نبود، پیشنهاد `ISSUE_LACKS_KNOWLEDGE`.
- [ ] H3.3 portهای `IssueReader`، `KnowledgeReader` و `KnowledgeRetriever`.

### H4. تخصیص مجری
- [ ] H4.1 use case `AssignExecutor`، با بررسی اینکه Executor مال همان Node باشد.
- [ ] H4.2 واکنش به `IssueDecomposed` برای پیشنهاد لینک دانش (اختیاری).

### H5. ذخیره‌سازی و رابط‌ها
- [ ] H5.1 `IKEGraphRepository` روی Postgres و migration `0013`.
- [ ] H5.2 query `IKEGraphReader`: لینک‌های Issue، Issueهای بدون دانش و مجریان یک موضوع.
- [ ] H5.3 API: `POST /issues/{id}/knowledge-links`، `GET /issues/{id}/knowledge-suggestions`، `POST /issues/{id}/executors`، `GET /nodes/{id}/ike-graph`.
- [ ] H5.4 CLI: `offline-rag ike link|suggest|assign|show`.
- [ ] H5.5 جدول روابط در صفحه pipeline (اختیاری).
- [ ] H5.6 تست integration، ADR 0022 و بخش `IKE_*` در `errors.md`.
