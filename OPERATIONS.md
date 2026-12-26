# دليل التشغيل — نظام الموارد البشرية (المحتسب HR)

هذا الملف هو المرجع لكل ما يخص السيرفر، النشر (deploy)، إدارة الزبائن، والأمان.
اقرأه قبل أي تعديل على السيرفر أو طريقة النشر. عند إنجاز أي مهمة من [قائمة المهام](#10-قائمة-المهام)
غيّر `[ ]` إلى `[x]` وأضف التاريخ، وسجّل التغييرات المهمة في [سجل التغييرات](#9-سجل-التغييرات).

> آخر تحديث: 2026-11-03

---

## 1. البنية باختصار

صورة باك إند **واحدة** لكل الزبائن، وواجهة **واحدة** لكل الزبائن. الذي يختلف لكل زبون: إعداداته وقاعدته وملفاته.

```
المتصفح / تطبيق الموبايل / برنامج البصمة
        │ https://<client>.almohtaseb-hr.com
        ▼
nginx (على السيرفر نفسه)
 ├── /          → ملفات الواجهة المشتركة مباشرة   /srv/hr/frontend/current/browser
 ├── /api/      → 127.0.0.1:<port>  → حاوية الزبون hr-<slug>  (gunicorn)
 └── /iclock/   → نفس الحاوية (ZKTeco ADMS/Push) — على المنفذ 80 بدون تحويل HTTPS
                                        │
                                        ▼
                         SQL Server (حاوية hr_sqlserver_temp)
                         قاعدة لكل زبون + مستخدم SQL خاص به
```

- **الباك إند:** صورة `hr-backend:<commit>` تُبنى من `Dockerfile.prod`، تعمل بـ gunicorn، والكود داخل الصورة.
  لكل زبون يُركَّب عند التشغيل: `app/config.py` (إعداداته وأسراره) و `uploads/` ومجلد نسخه الاحتياطية.
- **الواجهة:** بناء واحد `ng build --configuration production,saas` عنوان الـ API فيه نسبي (`/api`)،
  فيعمل البناء نفسه على دومين أي زبون.
- **العزل:** لكل زبون حاوية مستقلة، قاعدة مستقلة، مستخدم SQL يملك قاعدته فقط، `SECRET_KEY` مستقل
  (توكن زبون لا يعمل عند غيره)، ومجلد نسخ احتياطية مستقل. الحاويات تستمع على `127.0.0.1` فقط.

## 2. السيرفر

| البند | القيمة |
|---|---|
| السيرفر | Contabo VPS `38.242.132.87` — Ubuntu 24.04، 4 أنوية، 3.8GB RAM |
| الدخول | `ssh root@38.242.132.87` **بالمفتاح فقط** (كلمة السر معطّلة) + fail2ban |
| DNS | wildcard: أي `*.almohtaseb-hr.com` يشير للسيرفر تلقائياً (Contabo DNS) |
| الجدار الناري | ufw: يسمح فقط 22، 80، 443، و 8081 (أجهزة بصمة sdi بالـ IP، منذ 2026-12-17؛ كان لـ askf وأُغلق 2026-12-16) |
| منافذ Docker | Docker **يتجاوز ufw**؛ أي منفذ منشور يجب أن يكون على `127.0.0.1` أو يُضاف إلى `BLOCKED_PORTS` في `/usr/local/sbin/docker-port-guard.sh` (خدمة `docker-port-guard`، حالياً `1434 5000`) |
| SQL Server | حاوية `hr_sqlserver_temp` (2019 Express) على شبكة `hr_main_network`، ملف compose: `/root/sqlserver-new/` — رغم الاسم هي الإنتاج |
| الأسرار | `/root/.secrets/` (root فقط): `sql_sa`، `sql_hr_<client>`، `<client>_secret_key`. كل `config.py` لزبون يحوي أسراره أيضاً |
| أرشيف | `/root/archive/<name>-<date>/` — نسخ قواعد مُتحقَّق منها + ملفات قبل كل حذف أو نقل |
| نسخ احتياطي | `bash /root/backup_all_dbs.sh` ← كل القواعد إلى `/root/backups/<db>/`؛ مجدول يومياً 02:00 بتوقيت القاهرة عبر `/etc/cron.d/hr-db-backup` (لوج: `/var/log/hr-db-backup.log`) |
| موقع الشركة | حاوية `almohtaseb-hr-portfolio` (`almohtaseb-hr.com` → 127.0.0.1:5000) |

### البنية الجديدة على السيرفر
```
/srv/hr/
├── src/backend/              نسخة git من الباك إند (production) — منها تُبنى الصور، وفيها ops/hr
├── default-image             الـ commit المستخدم افتراضياً للزبائن الجدد و hr deploy
├── frontend/releases/<id>/   كل نسخة واجهة في مجلد
├── frontend/current          رابط للنسخة الفعّالة (التبديل = نشر/رجوع فوري)
├── shared/                   ملفات مشتركة (firebase-service-account.json)
├── logs/                     سجلات البناء والإنشاء
└── clients/<slug>/
    ├── client.env            DOMAIN, PORT, DB, IMAGE_TAG …  (يغيّره hr deploy)
    ├── compose.yml           مولَّد — لا تعدّله يدوياً
    ├── config.py             إعدادات وأسرار الزبون (600/640)
    └── uploads/              ملفات الزبون
```
- الأمر `hr` = `/usr/local/bin/hr` → `/srv/hr/src/backend/ops/hr` (مصدره هذا الريبو).
- النسخ الاحتياطية من داخل النظام لكل زبون: `/var/lib/docker/volumes/hr_backups/_data/<slug>/`.
- مواقع nginx: `/etc/nginx/sites-available/<domain>` (يولّدها hr). الشهادات Let's Encrypt تتجدد تلقائياً (`certbot.timer`).

### الزبائن الحاليون
`hr status` هو المرجع الدائم؛ هذا الجدول للتوثيق فقط.

| الزبون | الدومين | المنفذ الداخلي | القاعدة / مستخدمها | ملاحظات |
|---|---|---|---|---|
| jana | jana.almohtaseb-hr.com | 31003 | hr_1 / hr_jana | **إنتاج**. عبر الدومين فقط (أُغلقت منافذ IP:3000 و IP:4000 في 2026-11-25) |
| mm | mm.almohtaseb-hr.com | 31001 | hr_mm / hr_mm | أُنشئ بـ `hr new`؛ قاعدة `Arabic_CI_AS` |
| tayb | tayb.almohtaseb-hr.com | 31002 | hr_tayb / hr_tayb | أُنشئ بـ `hr new` في 2026-12-16 (مكان askf المحذوف)؛ قاعدة `Arabic_CI_AS`؛ أدمن `tayb` |
| sdi | sdi.almohtaseb-hr.com | 31004 | hr_sdi / hr_sdi | أُعيد إنشاؤه بـ `hr new` في 2026-12-12؛ قاعدة `Arabic_CI_AS`؛ الأدمن `sdi` (تغيّرت كلمة سره؛ `admin-initial-password` قديم)؛ العملات: ليرة سورية (افتراضية) + دولار؛ ADMS: `GED7253200239`، `GED7253200231`، `GED7253200242` عبر IP:8081 |

### المراقبة والتنبيهات
- **Uptime Kuma** (`ops/monitor/compose.yml`، حاوية `uptime-kuma` على `127.0.0.1:3901`، بياناته `/srv/monitor/uptime-kuma`)،
  اللوحة: `https://monitor.almohtaseb-hr.com` — المستخدم `adnan`، كلمة السر: `cat /root/.secrets/uptime_kuma_admin`.
  يراقب كل دقيقة: موقع و `/api/health` كل زبون (+ تنبيه قبل انتهاء الشهادة)، منافذ jana المباشرة، الموقع الرئيسي، منفذ SQL، واللوحة نفسها.
- **hr-health** (`ops/hr-health`، كل 5 دقائق عبر `hr-health.timer`) يرسل لمراقبات push في Kuma:
  الموارد والخدمات، حاويات الزبائن (الحالة، الصحة، إعادة تشغيل بعد تعطّل)، أحجام القواعد (حد Express 10GB)،
  مزامنة البصمة (`SYNC_CLIENTS`، بلا مزامنة 120 دقيقة في ساعات العمل 07–19 بتوقيت القاهرة)، ودخول SSH من IP جديد.
  الإعدادات والحدود والـ tokens: `/srv/monitor/health.env`. تشغيل يدوي: `/srv/hr/src/backend/ops/hr-health --verbose`.
- **لا تنبيهات (إيميل/بوت) حالياً** — قرار صاحب المشروع (2026-10-29): المراجعة يدوياً يومياً من اللوحة
  (المراقبات الحمراء + رسائل `health:` + سجل الأحداث). لتفعيلها لاحقاً: Kuma → Settings → Notifications
  (مثلاً Gmail SMTP بـ App Password إلى `adnanmouslli7@gmail.com`، مع "Apply on all existing monitors").
- **بعد إضافة زبون** أعد تشغيل التهيئة لإضافة مراقباته (آمنة للتكرار، لا تكرر الموجود):
  ```bash
  cd /srv/hr/src/backend/ops/monitor
  CLIENTS=$(for f in /srv/hr/clients/*/client.env; do . "$f"; printf '{"slug":"%s","domain":"%s"},' "$SLUG" "$DOMAIN"; done)
  docker run --rm --network hr_main_network -v "$PWD":/w:ro -e KUMA_USER=adnan \
    -e KUMA_PASSWORD="$(cat /root/.secrets/uptime_kuma_admin)" -e HR_CLIENTS="[${CLIENTS%,}]" -e SERVER_IP=38.242.132.87 \
    python:3.12-slim sh -c "pip install -q uptime-kuma-api==1.2.1 && python /w/setup_kuma.py"
  ```
  (يطبع tokens الـ push؛ لا حاجة لتحديث `health.env` إلا إن أُعيد إنشاء Kuma.)

**منافذ jana المباشرة:** أُغلقت في 2026-11-25 (nginx + ufw). الوصول عبر `https://jana.almohtaseb-hr.com` فقط.
الملف الاحتياطي غير المفعّل: `/srv/hr/clients/jana/nginx-legacy-ports.conf`. سجل قديم: `/var/log/nginx/jana-legacy.access.log`.

## 3. الكود والإعدادات (قواعد)

- **`run.py`** في git ويقرأ `HOST/PORT/DEBUG/CREATE_SUPER_ADMIN` من متغيرات البيئة ثم `app/config.py` ثم قيم آمنة (debug مطفأ).
- **`app/config.py`** خاص بكل بيئة وفي `.gitignore`. القالب **`app/config.example.py`** في git:
  أي إعداد جديد يُضاف للقالب (hr يولّد config.py لكل زبون منه، ويضيف إعدادات `BACKUP_*`).
- **`entrypoint.sh`** في git، ينتظر القاعدة باستخدام `config.py` (بلا كلمات سر).
- **`Dockerfile.prod` + `gunicorn.conf.py`**: عملية gunicorn **واحدة** × 8 threads، timeout 600s —
  لأن `create_app()` يعدّل بنية القاعدة عند الإقلاع وتعدد العمليات يكرر ذلك بالتوازي.
  `Dockerfile.prod.dockerignore` يمنع دخول الأسرار للصورة. `Dockerfile` المحلي للتطوير فقط.
- **تعديلات بنية القاعدة:** لا يوجد Alembic في الإنتاج، و `db.create_all()` لا يضيف أعمدة لجداول موجودة.
  العمود الجديد يُضاف في `create_app()` (`app/__init__.py`) بنمط "إن لم يوجد أضفه" الآمن للتكرار —
  هكذا تحصل كل قواعد الزبائن عليه تلقائياً عند أول تشغيل للصورة الجديدة.
- **الواجهة:** `environment.ts` كما هو للتطوير (⚠️ يشير حالياً إلى jana الإنتاج). بناء الزبائن يستخدم
  `--configuration production,saas` الذي يستبدل `api-target.ts` بـ `api-target.saas.ts` (`/api`).
- **لا تعدّل أي ملف متتبَّع في git على السيرفر يدوياً**: التعديل في git ثم نشر.
- **العملات لكل زبون:** في `config.py` للزبون `CURRENCIES = ['SYP', 'USD']` و `DEFAULT_CURRENCY = 'SYP'`
  (بلا إعداد = جنيه مصري فقط). كل موظف له عملة واحدة (`employees.currency`، فارغ = الافتراضية)، ومجاميع الرواتب منفصلة لكل عملة.
  لا تُغيَّر عملة موظف له سلف/مكافآت/جزاءات/بدلات (409). تغيير الإعداد يحتاج إعادة تشغيل الزبون فقط.

- **قواعد الرواتب لكل زبون:** من شاشة "إعدادات الرواتب" (المدير العام؛ جدول `payroll_settings`، تسري فوراً، مع سجل تغييرات).
  قبل أول حفظ تُقرأ من `PAYROLL = {...}` في `config.py` إن وُجد (الخيارات وشرحها في `app/services/payroll_settings.py`):
  بداية دورة الراتب، قسمة الراتب على أيام الشهر، خصم الغياب والإجازات، المكافآت والجزاءات، التعيين خلال الفترة.
  **زبون بلا إعدادات يبقى على الحساب القديم** (راتب أساسي بلا غياب ولا بصمات) حتى لا تتغير رواتبه عند التحديث.

## 4. النشر (Deploy)

المستودعات: الباك إند `adnanmouslli/human_resources_backend` والواجهة `adnanmouslli/human_resources` (فرع `production`).
السكربتات في `hr-dev/deploy/` على جهاز التطوير (Git Bash).

### الباك إند
```bash
git push origin production                     # أولاً
./deploy/deploy-backend-saas.sh                # كل الزبائن، واحد تلو الآخر
./deploy/deploy-backend-saas.sh jana           # زبون واحد
```
يكافئ يدوياً على السيرفر: `cd /srv/hr/src/backend && git pull && hr build && hr deploy --all`.
- `hr build` يبني `hr-backend:<commit>` (دقيقة تقريباً، ثوانٍ إن لم تتغير المكتبات) ويجعلها الافتراضية.
- `hr deploy` ينقل كل زبون للصورة ويتحقق من `/api/health`؛ إن فشل زبون **يرجع تلقائياً** للصورة السابقة ويتوقف قبل الباقين.
- التوقف لكل زبون ~5 ثوانٍ أثناء إعادة إنشاء الحاوية.
- **الرجوع:** `hr deploy <client> <tag-سابق>` (الصور المتاحة: `docker image ls hr-backend`).

### الواجهة
```bash
git push origin production                     # يُنصح (السكربت يحذّر إن وُجدت تعديلات غير مرفوعة)
./deploy/release-frontend-saas.sh              # بناء + رفع + تفعيل — لكل الزبائن معاً
```
- يرفع إلى `/srv/hr/frontend/releases/<commit>-<time>` ثم يبدّل `current` — بلا توقف، ويحتفظ بآخر 5 نسخ.
- **الرجوع:** `ssh root@38.242.132.87 'cd /srv/hr/frontend && ln -sfn releases/<old> current.tmp && mv -T current.tmp current'`.

### إن تغيّر الاثنان
انشر الباك إند أولاً (يجب أن يبقى متوافقاً مع الواجهة القديمة)، ثم الواجهة.

## 5. أوامر `hr` (على السيرفر كـ root)

| الأمر | الوظيفة |
|---|---|
| `hr status` | جدول الزبائن: الحالة، الصحة، الصورة، انتهاء الشهادة |
| `hr logs <client> [--since 10m] [--tail 100]` | سجلات حاوية الزبون |
| `hr build [ref]` | بناء صورة من git (افتراضياً `origin/production`) |
| `hr deploy <client\|--all> [tag]` | نقل زبون/الكل لصورة، مع رجوع تلقائي |
| `hr new <client> <domain>` | زبون جديد كامل (انظر 6) |
| `hr adopt <client> <domain>` | نقل زبون موجود من خارج البنية (استُخدم لـ askf و jana) |

## 6. إضافة زبون جديد

1. **الدومين:** نطاق فرعي `<name>.almohtaseb-hr.com` جاهز فوراً (wildcard). دومين خاص بالزبون: يضيف هو سجل
   `A` إلى `38.242.132.87` أولاً (`hr new` يتحقق ويرفض إن لم يكن يشير للسيرفر).
2. على السيرفر:
   ```bash
   HR_ADMIN_USER=<username> HR_ADMIN_PASSWORD='<password>' hr new <client> <domain>
   ```
   بدون `HR_ADMIN_PASSWORD` تُولَّد كلمة سر عشوائية وتُحفظ في `/srv/hr/clients/<client>/admin-initial-password`.
3. ينشئ: قاعدة `hr_<client>` **بـ `COLLATE Arabic_CI_AS`** (ضروري للنصوص العربية؛ بدونها تظهر الأسماء `????`)
   + مستخدم SQL يملكها فقط، `config.py` بأسرار عشوائية، الحاوية، nginx، شهادة SSL، ويتحقق من https.
   إن فشلت خطوة يطبع ما أُنشئ ليُنظَّف.
4. القاعدة فارغة + حساب `super_admin` واحد (لا يُستخدم `create_super_admin()` الذي ينشئ admin/admin).

## 6.1 مزامنة البصمة — ADMS/Push (أجهزة M2F PRO وأشباهها)

مسار **منفصل** عن Pull (`zkteco-sync` → `/api/fingerprint/sync`). لا يغيّر سلوك الأجهزة القديمة.

**على السيرفر (لكل زبون يفعّل ADMS):**
- الباك إند يعرّض: `/iclock/cdata`، `/iclock/getrequest`، `/iclock/devicecmd`
- nginx يمرّر `/iclock/` للحاوية؛ على المنفذ **80** يبقى `/iclock/` بدون تحويل HTTPS
- في `clients/<slug>/config.py` (اختياري):
  ```python
  ADMS_ENABLED = True
  ADMS_ALLOWED_SERIALS = ['UFS2253400795', 'UFS2253400796']  # فارغ = أي SN (تجربة فقط)
  ```

**عند الزبون (مثال askf — M2F PRO؛ askf حُذف في 2026-12-16، المثال للتوثيق):**
1. افصل اتصال برنامج ZKTime المستمر عن الأجهزة إن تعارض مع ADMS.
2. على الجهاز: **Comm → Cloud Server / ADMS**
   - Enable: ON
   - Server address: `askf.almohtaseb-hr.com`
   - Port: `80`
3. أعد تشغيل الجهاز.
4. تحقق: `curl -sS http://askf.almohtaseb-hr.com/iclock/getrequest?SN=TEST` → `OK`  
   ولوج الحاوية `hr logs askf` يظهر `ADMS getrequest` / `ADMS ATTLOG`.
5. بعد نجاح التجربة قيّد `ADMS_ALLOWED_SERIALS` بسيريالات الأجهزة الفعلية.

أجهزة askf المعروفة: `192.168.1.119` / SN `UFS2253400795`، `192.168.1.126` / SN `UFS2253400796`.

## 7. قواعد للعمل على هذا النظام (للمطوّر وللـ AI agent)

- **jana إنتاج:** أي تغيير على السيرفر يُعرض أولاً مع أثره ومدة التوقف، ولا يُنفَّذ إلا بموافقة صاحب المشروع. خطوة بخطوة.
- قبل أي حذف أو استبدال: نسخة احتياطية **مُتحقَّق منها** (`BACKUP … WITH CHECKSUM` + `RESTORE VERIFYONLY`) وأرشفة في `/root/archive/`.
- لا تطبع الأسرار أبداً. لتمرير كلمة سر لـ SQL: ملف `.sql` يحوي `$(VAR)` + `sqlcmd -v VAR="$VAR"` من البيئة
  (نمط `sql_run` في `ops/hr`). ملفات `.sql` المنسوخة للحاوية تحتاج `chmod 644` (sqlcmd يعمل كمستخدم mssql).
- عند تعديل ufw: فعّل أولاً `systemd-run --on-active=3m ufw --force disable` كصمام أمان، ثم اختبر اتصال SSH جديداً وألغه في نفس الأمر.
- الإنترنت على جهاز التطوير بطيء جداً (~30KB/s): البناء والتنزيلات واختبارات النقل تُجرى على السيرفر.
- قبل `git push`: `git fetch` وتأكد أن لا commits جديدة من غيرك. لا `--force` أبداً.
- لا تستخدم `docker compose down` في مجلدات البنية القديمة (أسماء مشاريع مشتركة)؛ احذف الحاويات بالاسم.
- بعد إنجاز أي بند من المهام: حدّثه هنا إلى `[x]` مع التاريخ.

## 8. الأمان — الوضع الحالي

| البند | الحالة |
|---|---|
| SSH | مفاتيح فقط (`/etc/ssh/sshd_config.d/00-hardening.conf`)، `PermitRootLogin prohibit-password`، fail2ban |
| ufw | مفعّل: 22/80/443 |
| SQL Server | المنفذ 1434 مغلق من الإنترنت؛ كلمة سر `sa` قوية؛ كل زبون بمستخدم يملك قاعدته فقط |
| التطبيق | gunicorn بلا debugger؛ `SECRET_KEY` عشوائي لكل زبون؛ الحاويات على 127.0.0.1 |
| Webmin | أُزيل |
| مفتوح بعد | endpoints البصمة بلا مصادقة، GitHub token على السيرفر — انظر المهام |

## 9. سجل التغييرات

### 2026-12-26 (الرواتب: إعداد خصم التأخير وتفاصيل المبالغ — نُشر لكل الزبائن: backend `4bcb648`، frontend `fb3c2d7`)
- sdi: حُفظت الإعدادات (بداية 26، أيام الدورة، غياب 1، إجازة 0، بلا خصم تأخير، مع المكافآت والجزاءات).
- إعداد جديد `deduct_delays` (افتراضي مفعّل): إيقافه يعني خصم الغياب فقط، بلا تأخير ولا خروج مبكر ولا استراحة زائدة.
- `breakdown` في رد الرواتب: بنود الإضافات والخصومات مع أيامها/مستنداتها؛ الشاشة تعرضها عند الضغط على المبلغ.
- مع `use_attendance`: موظف بلا مسمى وظيفي وله وردية يُحسب حسب ورديته (كان لا يُخصم غيابه).

### 2026-12-26 (خطأ 500 في ملف الموظف — backend فقط)
- `GET employees/<id>` كان يفشل لموظف له أكثر من صورة (ظهر في jana)؛ الآن يعيد أحدث صورة.

### 2026-12-26 (إغلاق ثغرة قراءة الرواتب — نُشر لكل الزبائن: backend `b5e035c`)
- كان أي حساب مسجّل يستطيع قراءة راتب أي موظف عبر الـ API: `payroll/employee/<id>/period`، `reports/payslip/<id>/period`، `payslip/<id>/preview`،
  `payslip/batch/html`، `GET employees/<id>`. الآن 403 لمن هو خارج النطاق (سجله هو، أو نطاق المدير، أو من يرى الكل).
- `departments/<id>/head` و `/managers`: حقل `salary` يعود `null` لغير المخوّل، وباقي الرد كما هو. اختبارات: `tests/test_salary_access.py`.
- أُضيف الفحص أيضاً إلى `reports/payslip-preview/<id>` احتياطاً (ملف `reports.py` غير مفعّل أصلاً).

### 2026-12-26 (الرواتب — نُشر لكل الزبائن: backend `0491e2b`، frontend `a07a8d3`)
- **شكوى sdi (الراتب دائماً هو الأساسي):** نظام الورديات لم يكن يخصم الغياب أصلاً، وكل البصمات كانت تُتجاهل
  (`checkInTime` من نوع `Time` والكود يفحص `datetime`)، والمكافآت والجزاءات لا تدخل الراتب، ودورة 26→25 لا تعطي الراتب كاملاً.
- الحساب الآن من الحضور بقواعد لكل زبون (`PAYROLL`)، وتنبيهات للحالات التي لم تُخصم (يوم بلا أي بصمة، موظف بلا رقم بصمة).
- الأداء: تحميل دفعة واحدة (`payroll_data.py`): 132 موظفاً من ~800 استعلام إلى 19. اختبارات: `tests/test_payroll.py`.
- بعد النشر: الزبائن الأربعة بلا إعدادات محفوظة (الحساب القديم). في jana موظفان على النظام الشهري يظهر لهما الآن تنبيه
  "تعذر حساب الراتب": كان الفشل نفسه يحدث سابقاً بصمت (راتب أساسي فقط، بلا سلف)؛ يُحل بتفعيل الحساب من الحضور.

### 2026-12-21 (sdi: جهازا بصمة إضافيان)
- `ADMS_ALLOWED_SERIALS = ['GED7253200239', 'GED7253200231', 'GED7253200242']` في `clients/sdi/config.py` + إعادة تشغيل sdi.
  الجهازان الجديدان حاولا في 19–20/12 وأخذا 403 (غير مسموحين) فتوقفا؛ بعد الإضافة: الثلاثة 200، وأي SN آخر 403.
- ⚠️ لا اتصال من شبكة المعمل (`201.4.69.41`) منذ 20/12؛ الجهاز الأول `…239` صامت منذ 2026-12-17 15:16 (سوريا)
  فلا حضور في sdi بعد 17/12. السبب على الأرجح عند المعمل (إنترنت/المنفذ 8081/إعداد الأجهزة) — بانتظار فحصهم.
  عند عودة الأجهزة قد ترفع سجلها القديم كاملاً: يُحذف ما قبل 2026-12-01 بعد نسخة احتياطية.

### 2026-12-17 (sdi: بيانات + أجهزة البصمة)
- sdi: تحديث من ملف الموظفين الثاني (رواتب، عملة، أرقام بصمة، مؤهلات، 3 موظفين جدد 107–109)، وحُذف موظفان غير موجودين فيه (4، 5).
  الراتب < 1000 اعتُبر دولاراً (8 موظفين). نسخة قبلها: `/root/archive/sdi-pre-excel3-20261217-1304/`.
  ملاحظة: كلمة سر أدمن sdi تغيّرت، فملف `clients/sdi/admin-initial-password` لم يعد صالحاً.
- nginx: بلوك المنفذ 80 لـ sdi و tayb كان من Certbot (تحويل كامل لـ HTTPS، فلا يصل ADMS) → صار مثل قالب `hr`: `/iclock/` بلا تحويل.
- sdi: منفذ **8081** (`listen 8081 default_server`، `/iclock/` فقط → 31004، والباقي 404) + `ufw allow 8081` لأجهزة لا تقبل إلا IP:
  على الجهاز `38.242.132.87` منفذ `8081`. متبقٍّ: تقييد `ADMS_ALLOWED_SERIALS` بسيريالات أجهزة sdi بعد نجاح الربط.
- ⚠️ جهازا askf القديمان (`UFS2253400795/96`) ما زالا مضبوطين على `38.242.132.87:8081`؛ عند فتح المنفذ أرسلا 6 بصمات دخلت sdi
  (أرقام بصمة متطابقة صدفة). مُنعا في nginx (`if ($arg_SN ...) return 403` على 8081) وحُذفت السجلات الستة
  (نسخة قبلها: `/root/archive/sdi-pre-attdel-20261217-1328/`). الدرس: قبل فتح منفذ ADMS قديم تحقق من `access.log` عمّن ما زال يتصل.
- sdi ربط أول جهاز بصمة: SN `GED7253200239` على `38.242.132.87:8081` (بالـ IP؛ الجهاز لا يقبل أحرفاً). رفع كل سجله القديم
  عند أول اتصال؛ حُذف الحضور قبل 2026-12-01 بطلب صاحب المشروع (993 سجلاً؛ نسخة قبلها: `/root/archive/sdi-pre-olddel-20261217-1409/`).
  ساعة الجهاز صحيحة. `ADMS_ALLOWED_SERIALS = ['GED7253200239']` في `clients/sdi/config.py` (+ إعادة تشغيل sdi) — أي SN آخر 403.
  متبقٍّ: أرقام البصمة لمعظم موظفي sdi غير مُدخلة (تُرفض بصماتهم) — بانتظار قائمة مستخدمي الجهاز.

### 2026-12-16 (عملات متعددة لكل زبون)
- ميزة العملات: `currency_service` + `GET /api/settings/currencies` + عمود `employees.currency` (يُضاف تلقائياً، NULL)،
  الرواتب و PDF والإشعارات والواجهة تعرض عملة الموظف، والمجاميع لكل عملة. أُزيل "جنيه" الثابت من الواجهة.
- قبل النشر: نسخة jana مُتحقَّق منها في `/root/archive/jana-pre-currency-20261216-2123/`. jana و mm و tayb بلا إعداد = جنيه كما كانت.
- sdi: `CURRENCIES = ['SYP', 'USD']`، `DEFAULT_CURRENCY = 'SYP'`.
- متبقٍّ: تطبيق الموبايل ما زال يعرض "ج.م" ثابتة.

### 2026-12-16 (backend `13dea7d`)
- **إصلاح 500 في jana:** جدول `employee_day_allowances` (بدلات اليوم، `ea0ae69` في 2026-11-16) لم يُنشأ في قاعدة jana القديمة
  (`db.create_all()` يعمل للقواعد الجديدة فقط)، فكان `GET /api/employees/<id>/day-allowances` وخطوة بدلات اليوم في الرواتب يفشلان.
  `create_app()` ينشئه الآن إن لم يوجد. مقارنة مخطط hr_1 مع hr_tayb: لا جداول ولا أعمدة ناقصة غيره.
- حُذفت مراقبات Kuma `jana: legacy IP:3000/4000` (المنافذ مغلقة منذ 2026-11-25) وأُزيلت من `setup_kuma.py`.
- فحص المراقبة: كل دخول SSH خلال 30 يوماً بمفتاح `adnanmouslli7` من عناوين VPN متغيرة (لا اختراق). على السيرفر مشروع غير موثّق
  `dyeops-demo` (`/root/dyeops-demo`) منفذه 48217 مفتوح للإنترنت؛ مفتاح `yazanmouslli6` لم يُستخدم منذ 30 يوماً؛ منطقة السيرفر `Europe/Berlin` (النسخ الاحتياطي بـ `CRON_TZ=Africa/Cairo`).

### 2026-12-16
- **حذف الزبون askf** (بطلب صاحب المشروع). كان فيه 226 موظف و 2475 سجل دوام. الأرشيف `/root/archive/askf-20261216/`:
  `hr_2-final.bak` (CHECKSUM + VERIFYONLY ناجح)، مجلد الزبون مع uploads و config.py، موقع nginx، أسراره، ونسخ التطبيق.
  حُذف: الحاوية `hr-askf`، nginx، الشهادة، القاعدة `hr_2` والمستخدم `hr_askf`، الأسرار، قاعدة ufw لـ 8081 (ADMS)، ومراقبات Kuma.
- **زبون جديد tayb** (`hr new tayb tayb.almohtaseb-hr.com`): `hr_tayb` بـ `Arabic_CI_AS`، المنفذ 31002، أدمن `tayb` (super_admin)، مراقبات Kuma.

### 2026-12-16 (نُشر: backend `770d1a4`، frontend `488556b`)
- **سبب الميزة:** في jana نُقل الموظف محمد محمود فرج (8269) من صيانة إلى مخازن نجف المول بـ "إزالة" ثم "تعيين" من شاشة التعيين.
  الإزالة الكاملة تحذف حساب الموظف ومعاملاته وموافقاته. المقارنة مع نسخة 02:00 أظهرت أنه لم يُفقد غير الحساب (11429) لأنه جديد،
  لكن تطبيق الموبايل على جهازه مرتبط بالحساب المحذوف: يحتاج تسجيل خروج ودخول بكلمة السر الافتراضية.
- نشر الباك إند تطلّب إرجاع `ops/hr` على السيرفر لنسخة git (كان معدّلاً يدوياً بنفس تغيير collation). `run-backend.sh` على السيرفر ما زال معدّلاً (نهايات أسطر CRLF فقط).
- **أمان:** كل مسارات التعديل في `routes/branch_dept.py` كانت **بلا فحص صلاحية**: أي مستخدم مسجّل (حتى الموظف) يستطيع
  إنشاء/حذف فرع أو قسم، تعيين نفسه رئيس قسم (`POST /api/departments/<id>/head/<user>`)، أو نقل/إزالة أي موظف
  (`PUT /api/employees/<id>/assignment`، وطلبها الفارغ يحذف حساب الموظف ومعاملاته). الآن كلها للمدير العام فقط
  (`super_admin_required` في `utils.py`)، ومثلها `DELETE /api/employees/<id>/assignment`. الواجهة كانت تعرضها للمدير فقط أصلاً.
  قوائم `GET /api/departments|branches/<id>/employees` (فيها الرواتب) و `/api/employees/unassigned` صارت لمن يرى الكل أو للمدير ضمن نطاقه.
- **نقل موظف بين الأقسام** مع سجل: `POST /api/employees/<id>/transfer` (`department_id`، `branch_id?`، `effective_date?`، `reason?`، `notes?`)
  للمدير العام ولرئيس الفرع بين أقسام فروعه؛ يرفض أصحاب المناصب الإدارية (409). جدول جديد `employee_transfers`
  (يُنشأ تلقائياً في `create_app`). السجل: `GET /api/employees/<id>/transfers` و `GET /api/employee-transfers`.
  `GET /api/employees/<id>/transfer-options` يعيد هل يستطيع المستخدم النقل وإلى أي فروع/أقسام (للواجهة).
  الواجهة: تبويب "النقل والسجل" + زر "نقل إلى قسم آخر" في صفحة تفاصيل الموظف (`employee-transfers` component).
  رئيس القسم الجديد يرى كل سجلات الموظف، والمعاملات المعلقة تنتقل لموافقته تلقائياً. اختبارات: `tests/test_employee_transfer.py`.

### 2026-12-12
- **إعادة إنشاء الزبون sdi** (`HR_ADMIN_USER=sdi hr new sdi sdi.almohtaseb-hr.com`) بعد حذفه سابقاً (بين 2026-11-28 و 2026-12-12، غير موثّق).
  فُحصت النسخ القديمة `/root/backups/hr_sdi/` (آخرها 2026-11-28): القاعدة كانت فارغة (حساب الأدمن فقط) وبـ collation لاتيني،
  فلم تُستعد. الجديدة: `hr_sdi` بـ `Arabic_CI_AS`، المنفذ 31004، health 200، شهادة حتى 2027-03-12. أُضيفت مراقبات Kuma `sdi: site` و `sdi: api`.
- استيراد موظفي sdi عبر الـ API (من ملف إكسل الزبون): وردية "الوردية الصباحية" 08:00–17:00 الأحد–الخميس (الجمعة والسبت عطلة)،
  67 مسمى وظيفي (`shift_system`)، 106 موظفين دائمين بنظام ورديات مربوطين بها. الكود = الرقم التسلسلي في الملف،
  القسم والتخصص في الملاحظات. بلا أقسام (ربط القسم ينشئ حساب مستخدم بكلمة السر الافتراضية) وبلا أرقام بصمة.

### 2026-12-10
- دور جديد **`hr_viewer`** (موارد بشرية: عرض ومتابعة فقط لكل الموظفين). قفل مركزي في `token_required` يرفض أي طلب تعديل منه
  إلا ما يخص حسابه. الواجهة: قائمة خاصة + `*appCanEdit` يخفي أزرار التعديل. backend `d6addfd`، frontend `d27250e`.
- **أمان:** `POST /api/auth/register` و `PUT /api/auth/update/<id>` كانا **بلا مصادقة** (أي أحد ينشئ super_admin أو يغيّر أي حساب) —
  الآن register للمدير فقط، و update للمستخدم على اسمه/كلمة مروره فقط أو للمدير. `change-password` كان يسمح لأي مستخدم
  بتغيير كلمة مرور أي حساب (ولا يتحقق من القديمة) — الآن لحسابه مع القديمة، أو للمدير. تحقّق بعد النشر: 401 بلا توكن على الزبائن الثلاثة.
- نُشرت مع الواجهة أيضاً `64afab1` (سبب الإجازة الإلزامي) التي لم تكن قد أُصدرت.
- **البصمة الذاتية لا تنزل معتمدة مباشرة** (backend `b732f54`): المفعّل له `allow_manual_attendance` (موظف أو مدير) يسجّل
  من التطبيق لكنها pending بانتظار من فوقه. أُغلقت 3 طرق كانت تنزّلها مباشرة: الانصراف الذاتي على سجل معتمد (يعيده الآن pending،
  ويُرفض على سجل مرفوض)، `checkout-by-id` (كان بلا أي فحص)، و `/api/monthly-attendance` (بلا أي فحص) → `User.can_modify_attendance_of`.

### 2026-11-28
- زبون جديد **mm** (`mm.almohtaseb-hr.com`). أول إنشاء كان بـ collation لاتيني فظهرت الأسماء `????`؛ أُعيد إنشاء `hr_mm` بـ `Arabic_CI_AS` وإعادة الاستيراد.
- `hr new` صار ينشئ القواعد بـ `COLLATE Arabic_CI_AS` (مثل hr_1/hr_2) حتى لا تتكرر المشكلة.

### 2026-11-25
- إغلاق منافذ jana المباشرة 3000/4000: تعطيل `sites-enabled/jana-legacy-ports` + حذف قواعد ufw. الوصول عبر الدومين فقط.

### 2026-11-17
- جدولة نسخ احتياطي يومي لكل قواعد SQL: `/etc/cron.d/hr-db-backup` الساعة 02:00 بتوقيت القاهرة (`/root/backup_all_dbs.sh` → `/root/backups/`، لوج `/var/log/hr-db-backup.log`).

### 2026-11-03
- دعم **ZKTeco ADMS/Push** لأجهزة M2F PRO (مثل askf) عبر `/iclock/*` بدون المساس بـ `/api/fingerprint/sync` (Pull).
- nginx: `location /iclock/` + استثناء HTTP على منفذ 80 للأجهزة التي لا تدعم HTTPS.
- إعدادات اختيارية في `config.py`: `ADMS_ENABLED`، `ADMS_ALLOWED_SERIALS`.

### 2026-10-28
- فحص شامل للسيرفر. نسخ احتياطي لكل القواعد.
- SSH بالمفاتيح فقط + fail2ban. حذف Webmin. jana nginx → `127.0.0.1:3000`.
- إيقاف debugger في jana. `run.py` أصبح في git ويقرأ الإعدادات من `config.py` (commit `c62b794`).
- إغلاق المنفذ 1434 (كان يتعرض لهجوم تخمين: 34,584 محاولة على `sa` بلا نجاح) وخدمة `docker-port-guard`.
- حذف الزبائن المنتهين: saleh, al-azhar (hr_3), alwahed (hr_4), abozafer (hr_5) — مؤرشفين.
- ufw مفعّل (22/80/443)، إغلاق المنفذ 5000.

### 2026-10-29
- `SECRET_KEY` عشوائي لـ jana و askf (كان `"test"` = إمكانية تزوير توكن أدمن). سجّل كل المستخدمين خروجاً.
- مستخدمو SQL مستقلون `hr_jana` و `hr_askf`، تغيير كلمة سر `sa`. `entrypoint.sh` في git بلا كلمات سر (`982cb50`).
- تنظيف: حذف قواعد hr_riyad و hr-test و test، مجلد clients/test، شهادة afnantex، 12 حاوية ميتة وصور (تحرير 57GB).
- إغلاق المنفذ 3001 (debugger askf القديم).
- تعديل برنامج مزامنة البصمة محلياً (الدومين + `X-Sync-Key`) — بانتظار تطبيقه عند jana.
- **البنية الجديدة:** `Dockerfile.prod`، `gunicorn.conf.py`، بناء الواجهة `saas`، الأمر `ops/hr`، `/srv/hr`.
- زبون جديد **sdi** بـ `hr new`. إصلاح restore الذي يرجع 500 رغم النجاح (`c9b3f30`).
- نقل **askf** ثم **jana** إلى البنية الجديدة بـ `hr adopt` (بلا تسجيل خروج، بلا توقف للدومين، ~2.6 ثانية للمنافذ المباشرة).
  حذف بنية askf القديمة. حاويات jana القديمة **موقوفة** للرجوع.
- `deploy-jana.sh` أُلغي واستُبدل بـ `deploy-backend-saas.sh` و `release-frontend-saas.sh`.
- **المراقبة:** Uptime Kuma (`monitor.almohtaseb-hr.com`، 16 مراقبة) + `hr-health` كل 5 دقائق (المرحلتان 1 و 2).

## 10. قائمة المهام

### مُنجز
- [x] SSH بالمفاتيح + fail2ban + حذف Webmin (2026-10-28)
- [x] إغلاق 1434/5000/3001 من الإنترنت + ufw (2026-10-28/29)
- [x] إيقاف debugger + `run.py` و `entrypoint.sh` في git (2026-10-28/29)
- [x] `SECRET_KEY` عشوائي + مستخدم SQL لكل زبون + كلمة سر `sa` جديدة (2026-10-29)
- [x] حذف الزبائن المنتهين والقواعد والملفات غير المستخدمة (2026-10-28/29)
- [x] البنية الجديدة + `hr` + زبون sdi + نقل askf و jana (2026-10-29)
- [x] إلغاء `deploy-jana.sh` وسكربتات النشر الجديدة (2026-10-29)
- [x] مراقبة المرحلة 1 (Uptime Kuma) والمرحلة 2 (`hr-health`) (2026-10-29)

### مفتوح — أمان
- [ ] **مصادقة endpoints البصمة** `/api/fingerprint/sync|check-in|check-out|sync-excel` (حالياً مفتوحة لأي أحد).
      برنامج المزامنة جاهز محلياً (`Egypt-Project/برنامج المزامنة للسيرفر/zkteco-sync`: دومين + `X-Sync-Key` من `sync_key.txt`).
      **بانتظار أن تطبّقه jana** — لا تفعّل الفحص قبل ذلك. ثم: decorator `sync_key_required` + `SYNC_API_KEY` و `SYNC_KEY_MODE` (off|log|enforce) في config.py → log → enforce.
- [x] **إغلاق منافذ jana المباشرة 3000/4000** (2026-11-25): أُزيل `sites-enabled/jana-legacy-ports` + `ufw delete allow 3000/tcp` و `4000/tcp`. الدومين يعمل (health 200).
- [ ] استبدال GitHub token في `/root/.git-credentials` بـ deploy key للقراءة فقط.
- [ ] تحديثات النظام (~98 حزمة) + reboot — يحتاج نافذة توقف.
- [ ] (صاحب المشروع) تغيير كلمة سر root بـ `passwd` (للـ VNC console) وحذف `Egypt-Project/password_vps.txt`.
- [ ] (صاحب المشروع) sdi أُعيد إنشاؤه بكلمة سر عشوائية (2026-12-12): سلّمها للزبون واطلب تغييرها بعد أول دخول، ثم احذف `clients/sdi/admin-initial-password`.

### مفتوح — تطبيقات
- [x] **تفعيل قواعد الرواتب في sdi** (2026-12-26).
- [ ] **sdi:** دورة 26/11–25/12 لا تُعتمد كما هي (البصمات بدأت فعلياً بين 14 و21/12 فيظهر غياب غير حقيقي)، ومراجعة أرقام بصمة 11 موظفاً بلا أي حضور.
- [x] **صلاحيات الرواتب** (2026-12-26): كل مسار يعيد راتب موظف محدد يفحص `User.can_view_employee`. أي مسار جديد يعيد راتباً يجب أن يستخدمها.
- [ ] `app/routes/reports.py` غير مسجّل في `create_app()` (كل مساراته 404). قبل تفعيله: أضف فحص الصلاحية لتقرير الحضور لموظف واحد.
- [ ] **تطبيق الموبايل:** `lib/core/constant/App_link.dart` معدّل محلياً إلى `https://jana.almohtaseb-hr.com/api` (غير مرفوع ولا منشور) — إصدار نسخة جديدة.
- [ ] تطبيق الموبايل: تسجيل خروج تلقائي عند 401 (حالياً يعيد إرسال توكن منتهٍ للأبد).
- [ ] تطبيق الموبايل لعدة زبائن (كود الشركة عند الدخول → دومينها).
- [ ] خطأ قديم: `'date' is not a recognized built-in function` في فحص غياب الموظف (SQL Server لا يدعم الدالة).
- [x] **ADMS/Push** لأجهزة M2F PRO (askf): endpoints `/iclock/*` + nginx (2026-11-03). مسار Pull القديم يبقى كما هو.
      ضبط الجهاز عند الزبون: Cloud/ADMS → `askf.almohtaseb-hr.com` منفذ `80`، ثم تقييد `ADMS_ALLOWED_SERIALS`.
      (jana إن بقيت أجهزة Pull قديمة تبقى على `zkteco-sync`.)

### مفتوح — البنية والتشغيل
- [ ] **نسخ احتياطي مجدول** لكل الزبائن (القواعد + uploads) + نسخة خارج السيرفر (rclone) + تنبيه عند الفشل.
- [~] تنبيهات الإيميل/البوت — **أُلغيت بقرار** (2026-10-29): مراجعة يومية يدوية للوحة بدلاً منها.
- [ ] (اختياري، إن عادت الحاجة للتنبيهات) مراقبة خارجية للسيرفر نفسه (UptimeRobot مجاني) — Kuma على نفس السيرفر لا يرى توقف السيرفر كله.
- [ ] مراقبة المرحلة 3: Beszel (الموارد والحاويات بالرسوم البيانية).
- [ ] مراقبة المرحلة 4: Sentry لأخطاء الباك إند والواجهة (`sentryDsn` موجود في environment).
- [ ] `hr new` / `hr adopt` يضيفان مراقبات الزبون تلقائياً (حالياً: إعادة تشغيل setup_kuma.py يدوياً).
- [ ] ضبط حد مزامنة البصمة بعد مراقبة نمط jana الليلي (هل الجهاز يعمل ليلاً؟).
- [ ] أمر `hr remove <client>` (نسخة نهائية + أرشفة + حذف).
- [ ] بعد استقرار jana: حذف حاويتي `hr_flask_riyad` و `hr-frontend-riyad` وصورهما، وأرشفة `/root/hr`.
- [ ] تنظيف المجلدات القديمة: `/root/hr2`، `/root/hr_any`، `/root/hr_multi_tenant`، `/root/human_resources`، `/root/human_resources_backend`، `/root/dist`، `/root/sqlserver` + 22 volume غير مستخدم (افحص محتواها قبل الحذف).
- [ ] حاوية SQL: إعادة إنشائها لإصلاح healthcheck (مسار sqlcmd خاطئ → unhealthy دائماً) وإزالة كلمة سر `sa` القديمة من env — يحتاج توقف للقواعد.
- [ ] القواعد على `FULL recovery` بلا نسخ للـ log (ملفات log تكبر) — `SIMPLE` أو نسخ log.
- [ ] حد حجم سجلات Docker عامّاً (`/etc/docker/daemon.json`) و journald (4GB حالياً).
