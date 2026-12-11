# نیازمندی نمایش خروجی مراحل استراتژی v1 با Plotly

## هدف و دامنه

برای هر اجرای replay، خروجی قابل بررسی مراحل دریافت ورودی و آماده‌سازی اولیه، تولید سیگنال، تولید سفارش و مدیریت پوزیشن را به شکل نمودار تعاملی کندلی فراهم کنید. نمودار باید نتیجهٔ هر مرحله را در زمان و قیمت مربوطه روی بازار نشان دهد و برای بررسی دستی در notebook و به صورت HTML روی دیسک در دسترس باشد. این کار فقط لایهٔ مشاهده و گزارش است؛ هیچ قاعدهٔ معامله، تصمیم دامنه، ورودی replay یا معنای رویداد را تغییر نمی‌دهد.

## الزامات کاربر

- از Plotly برای ساخت نمودار و خروجی استفاده شود.
- نمودار اصلی از کندل‌ها تشکیل شود؛ دادهٔ خام tick به صورت نقطه، خط، trace یا لایهٔ نموداری نمایش داده نشود. Tickهای ورودی replay همچنان می‌توانند برای محاسبات سیگنال مصرف شوند.
- همهٔ timeframeهای کندلی که در همان اجرا/مرحله استفاده شده‌اند روی نمودار قابل انتخاب باشند و هرکدام مستقل از بقیه روشن/خاموش شوند. نام timeframe در legend مشخص باشد و نمودار با روشن/خاموش‌کردن لایه‌ها قابل خواندن بماند. timeframe از داده/metadata واقعی همان اجرا استخراج شود؛ فهرست ثابت M5/M15 فرض نشود.
- نقطهٔ ساخت سیگنال با زمان و قیمت قابل تشخیص باشد و نشانگر یا متن آن نوع/family و جهت سیگنال را نشان دهد. hover جزئیات شناسه، زمان، قیمت، zone و نتیجه/علت تصمیم را در صورت وجود در artifact نشان دهد.
- روی همان محور زمان-قیمت، خروجی سفارش و مدیریت پوزیشن قابل پیگیری باشد: intent/نوع سفارش و وضعیت تصمیم، و رویدادهای موجود پوزیشن مانند submission، fill، close، rejection یا تغییر وضعیت؛ سطح entry/SL/TP و خروج فقط وقتی از دادهٔ معتبر همان اجرا موجود است. اطلاعات مفقود به عنوان مفقود باقی بماند و از روی نمودار استنتاج نشود.
- زمینهٔ مرحلهٔ ورودی/آماده‌سازی شامل بازهٔ زمانی، نماد، broker، timeframeهای موجود، تعداد/کیفیت ردیف‌های کندلی، warm-up و منابع ورودی/هش آن‌ها به صورت annotation یا summary همراه نمودار باشد؛ خود tickها روی نمودار نیایند.
- نمودارها و خلاصهٔ قابل مشاهده در فایل Jupyter Notebook خروجی همان اجرا قرار گیرند. سلول‌های notebook باید خروجی‌های Plotly را واقعاً render کنند، نه اینکه فقط مسیر HTML یا کد شکل را چاپ کنند.
- HTML هر نمودار در طول اجرا، بعد از آماده‌شدن همان خروجی، در پوشهٔ اجرای همان run ذخیره شود. HTML برای بازشدن آفلاین self-contained باشد (Plotly JS داخل فایل) و نام/مسیر آن در همان لحظه ثبت شود.
- پس از پایان اجرا، manifest خروجی run فهرست کامل artifactهای تولیدشده را داشته باشد: notebook، HTML هر نمودار، خروجی‌های مرحله‌ای قبلی، manifestهای مرحله، و provenance موجود؛ برای هر فایل حداقل نام منطقی، مسیر، نوع محتوا، مرحله/نمودار مربوط و وضعیت تولید ثبت شود. فایل نهایی manifest باید خودش آخرین فایل ثبت‌شده/نهایی باشد و مسیرش در CLI گزارش شود.
- خروجی‌های مرحله‌ای immutable و مرجع ورودی هر مرحله حفظ شوند. فایل‌های نمودار و notebook افزوده‌های گزارش run باشند و جای artifact یا manifest معتبر مراحل را نگیرند.

## قرارداد نمایش به تفکیک مرحله

| مرحله | محتوای لازم برای بازبینی |
| --- | --- |
| دریافت ورودی و آماده‌سازی اولیه | کندل‌های timeframeهای حاضر در ورودی، محدودهٔ زمانی، zoneهای فعال و مشخصات داده/warm-up؛ هیچ trace از tick خام نمایش داده نشود. |
| تولید سیگنال | کندل‌ها و marker زمان/قیمت هر سیگنال؛ family/type، BUY/SELL، شناسه و جزئیات zone/علت از artifactهای سیگنال. نبود سیگنال باید در summary صریح باشد. |
| تولید سفارش | کندل‌ها، signal مرتبط، نوع/سمت intent سفارش، تصمیم پذیرش/رد و دلیل ثبت‌شده، و سطوح قیمت موجود؛ intent شبیه fill یا سفارش ارسال‌شده نمایش داده نشود مگر رویداد آن در ورودی ثبت شده باشد. |
| مدیریت پوزیشن | کندل‌ها و رویدادهای lifecycle ثبت‌شده، شناسهٔ سفارش/پوزیشن، entry/exit و SL/TP موجود، وضعیت و PnL ثبت‌شده. رویدادهای شبیه‌سازی‌شده و ضبط‌شده در legend/annotation از هم قابل تفکیک باشند. |

یک نمودار مستقل برای هر مرحلهٔ دارای داده تولید شود تا لایه‌ها و نتیجهٔ هر گام با manifest ورودی‌اش قابل ردیابی بمانند. اگر مرحله‌ای دادهٔ نموداری ندارد، به‌جای نمودار ساختگی در notebook/manifest علت «بدون دادهٔ قابل نمایش» ثبت شود.

## الگوهای قابل استفاده از کد موجود

این توابع فقط الگو/قطعهٔ قابل استفاده‌اند؛ هیچ‌کدام در وضع فعلی renderer کامل نمودار Plotly برای نیازمندی حاضر نیستند. پیش از پیاده‌سازی، قرارداد ستون‌ها و artifactهای v1 را منبع حقیقت داده قرار دهید.

| منبع | بخش قابل استفاده | نحوهٔ استفاده و محدودیت |
| --- | --- | --- |
| [`src/helper/importer.py`](../../src/helper/importer.py) | import موجود `plotly.graph_objects as go` و export آن با نام `go` | می‌تواند الگوی import یا دسترسی موجود به `graph_objects` باشد. این فایل plotter، figure builder یا HTML writer ندارد؛ renderer جدید را به helper عمومی وابسته نکنید اگر لایه‌بندی معماری v1 چنین وابستگی‌ای را نامناسب می‌کند. |
| [`src/infrastructure/xau_usd/visual.py`](../../src/infrastructure/xau_usd/visual.py) و mirror آن [`archive_not_used_trash/src-old/infrastructure/xau_usd/visual.py`](../../archive_not_used_trash/src-old/infrastructure/xau_usd/visual.py) | `zone_color(priority)` و اعتبارسنجی/گسترهٔ زمانی zone در `draw_xau_zone(...)` | فقط نگاشت priority به رنگ و معنای مستطیل بازهٔ zone را برای traceهای Plotly بازاستفاده کنید. `ChartObjectBackend`، `draw_xau_zone` و objectهای MT5 مستقیماً renderer Plotly نیستند؛ backend مخصوص MT5 را وارد مسیر گزارش Python نکنید. دو فایل در حال حاضر عملاً هم‌محتوا هستند. |
| [`archive_not_used_trash/src-old/application/xauusd_trading_strategy_1_vector/reporting.py`](../../archive_not_used_trash/src-old/application/xauusd_trading_strategy_1_vector/reporting.py) | `print_strategy_summary(...)` و `_print_strategy_summary(...)` | دسته‌بندی summary موجود برای شمارش خانواده‌های سیگنال و آمار intent/order/position، trend و zone engagement را پس از تطبیق با artifactهای schema فعلی می‌توان بازنویسی/اقتباس کرد. وابستگی‌های پکیج آرشیوی و schema قدیمی را منتقل نکنید. |
| [`archive_not_used_trash/src-old/application/xauusd_trading_strategy_1_vector/reporting.py`](../../archive_not_used_trash/src-old/application/xauusd_trading_strategy_1_vector/reporting.py) | `save_results_to_file(...)` و `_write_row_groups(...)` | الگوی خواندن خروجی از manifest و نگهداری artifactها به تفکیک روز/مرحله قابل مطالعه است؛ writer فعلی Parquet است و نیاز HTML/notebook را پیاده نمی‌کند. برای chart data، artifact مرجع فعلی را بخوانید و فرمت قدیمی را جایگزین نکنید. |
| [`archive_not_used_trash/src-old/presentation/vectorbt_backtest_report.py`](../../archive_not_used_trash/src-old/presentation/vectorbt_backtest_report.py) | فقط اشارهٔ تاریخی به گزارش‌سازی | بدنهٔ report در فایل comment شده و مسیر Vectorbt/`on_tick` قدیمی است؛ تابع اجرایی قابل اقتباس برای نمودار این نیاز نیست. منطق سیگنال/سفارش آن را فعال یا کپی نکنید. |
| [`archive_not_used_trash/src-old/application/xauusd_trading_strategy_1_vector/__main__.py`](../../archive_not_used_trash/src-old/application/xauusd_trading_strategy_1_vector/__main__.py) | محل اتصال گزارش در CLI قدیمی، در حد مطالعهٔ جریان فراخوانی | قبل از اقتباس بررسی شود؛ کد به runner و مدل‌های منسوخ متصل است و مبنای قرارداد CLI یا lifecycle اجرای v1 نیست. |

در کد فعلی، جست‌وجوی `go.Figure`، `go.Candlestick`، `add_trace`، `write_html` و `show()` renderer Plotly فعالی پیدا نکرد؛ `pyproject.toml` وابستگی `plotly==6.9.0` را دارد. بنابراین پیاده‌سازی باید figure builder، writer و notebook output را اضافه کند، نه اینکه وجود plotter آماده را فرض کند. کد `src/infrastructure/xau_usd/visual.py` نیز فقط abstraction اشیای چارت MT5 است و معادل نمودار Python نیست.

## معماری و اتصال پیشنهادی

- نمایش در لایهٔ `src/presentation/` باشد؛ محاسبات استراتژی در domain/use case تغییر نکند. از قراردادهای نتیجهٔ مراحل و `StageManifest`/`ArtifactReference` فعلی برای یافتن داده و حفظ provenance استفاده شود.
- یک سازندهٔ figure دادهٔ کندلی هر timeframe و لایه‌های مشخص‌شدهٔ همان مرحله را دریافت کند. کندل‌ها `Candlestick` باشند؛ سیگنال/سفارش/رویداد با scatter یا shape روی محور کندلی قرار گیرند. traceهای خام tick مطلقاً ساخته نشوند.
- برای روشن/خاموش‌کردن مستقل timeframeها، trace نام‌گذاری‌شده و legend group مستقل برای هر timeframe بسازید؛ visibility اولیه، hover و رنگ/نمادها در کل مراحل یکنواخت و قابل تشخیص باشند.
- figure یکسان هم در خروجی notebook نمایش داده شود و هم به HTML متناظر همان مرحله serialize شود؛ از تولید دو figure با منطق دادهٔ متفاوت پرهیز شود.
- notebook و HTML را کنار artifactهای اختصاصی run در data root تنظیم‌شده ذخیره کنید. تولید notebook باید قابل بازتولید و headless باشد و اجرای CLI برای نوشتن آن به kernel تعاملی Jupyter وابسته نشود.
- پس از اتمام مراحل، گردآورندهٔ run فهرست را از فایل‌های واقعاً نوشته‌شده و manifestهای معتبر بسازد؛ فایل‌های موجود/قدیمی پوشه را به اشتباه خروجی اجرای جاری اعلام نکند. شکست تولید نمودار یا notebook در manifest به‌وضوح ثبت شود و باعث اعلام run موفق کامل نشود.

## معیارهای پذیرش

- اجرای replay با دادهٔ چند timeframe یک chart کندلی برای هر مرحلهٔ قابل نمایش می‌سازد؛ timeframeها در legend جداگانه روشن/خاموش می‌شوند.
- در HTML و notebook هیچ trace یا نقطه‌ای از tick خام وجود ندارد؛ در عین حال نتیجهٔ signal/order/position و زمان/قیمت آن‌ها با artifact ورودی تطبیق دارد.
- marker سیگنال نوع/family و جهت را نشان می‌دهد؛ intent سفارش از fill تفکیک شده و lifecycle فقط رویدادهای واقعی ورودی را گزارش می‌کند.
- notebook خروجی‌های تعاملی قابل مشاهده دارد و HTMLهای خودبسندهٔ هر نمودار در حین run ذخیره می‌شوند.
- manifest نهایی همان run همهٔ فایل‌های تولیدشده را با مسیر دقیق و مرحله فهرست می‌کند؛ فایل قدیمی از اجرای دیگر وارد فهرست نمی‌شود.
- اجرای بدون سیگنال/سفارش/رویداد و ورودی خالی/ناقص به‌صورت صریح و بدون دادهٔ ساختگی قابل نمایش است.
- آزمون‌های renderer ساختار معنایی figure را بررسی می‌کنند (نوع trace، نام timeframe، visibility، markerها، نبود tick trace)؛ فایل HTML/notebook نیز در تست‌های کوچک قابل بازخوانی/اعتبارسنجی است. شواهد آزمون را با نمودار واقعی run و تطبیق artifactها تکمیل کنید.

## مرزهای باز

- این TODO نیازمندی ارائه می‌کند و به معنی تأیید تغییر در قراردادهای فعلی manifest، lifecycle notebook یا schemaهای stage نیست؛ طراحی آن‌ها باید با قراردادهای موجود سازگار شود.
- نمایش نتایج شواهد parity با EA یا مجوز اجرای زنده نیست. هر تفاوت ثبت‌شده باید از artifact/provenance خوانده شود، نه از ظاهر نمودار نتیجه‌گیری شود.
