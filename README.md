# x-tarayici

Bu program @newscenter724 hesabının X akışlarını uzun bir tarayıcı oturumunda okur. Okuduğu tweet'leri news tablosuna yazar: hangi ülke sekmesine gideceği `linkler` sekmesindeki kategoriden belirlenir. Program Tampermonkey'in yerini alır ve news Apps Script'teki aynı `doGet`/`doPost` uç noktasını kullanır. Apps Script'te değişiklik gerekmez.

İki iş akışı (workflow) var:

| İş akışı | Dosya | Ne okur | Ne zaman (TR saati) |
|---|---|---|---|
| X tarama (genel 20-24) | `x-tarama.yml` | Ana akışta **Takip edilenler** sekmesi | Her gün 20:00 – 24:00 |
| X tarama (Türkiye 00:05-18) | `x-turkiye.yml` | "türkiye haber" X listesi (`LISTE_ID`) | Her gün 00:05 – 18:00, dört parça halinde |

## Nasıl çalışır
1. Program önce news uç noktasından takip edilecek X hesaplarının listesini alır. Bunlar `linkler` sekmesinde RSS sütunu boş olan X satırlarıdır.
2. Ardından Playwright ile Chromium'u açar. Tarayıcıya @newscenter724 çerezleri verilir ve trafik varsayılan olarak Tor üzerinden geçer.
3. Oturum boyunca **tek bir tarayıcı** açık kalır ve her `ARALIK_DK` dakikada bir şu tur çalışır: sayfa yenilenir, akışta aşağı kaydırılır, bulunan tweet'ler gönderilir.
   - **İlk tur:** `GERI_SAAT` saat geriye inene kadar kaydırır. En fazla `MAX_KAYDIRMA` kez kaydırır.
   - **Sonraki turlar:** 1 saat geriye iner, en fazla 40 kez kaydırır. Bu değerler kodda sabittir.
   - **Durma koşulu:** Bir kaydırmada yüklenen tweet'lerin **hepsi** hedef süreden eskiyse ve bu iki kaydırmada üst üste olursa kaydırma biter. Tek bir eski tweet kaydırmayı durdurmaz; alıntı, reklam ya da sabitlenmiş tweet olabilir.
4. Tweet'ler sayfanın kendi ağ yanıtlarından okunur. Bu yanıtlar `HomeLatestTimeline`, `HomeTimeline` ve `ListLatestTweetsTimeline` istekleridir. Ağ yanıtı okunamazsa program ekrandaki tweet kartlarını okur. Retweet'ler ve yanıtlar atlanır, t.co linkleri gerçek adreslerine çevrilir.
5. Her hesabın tweet'leri `doPost` ile gönderilir. Uç nokta tekrarları ayıklar ve tweet'leri ilgili sekmeye, Özet'e ve Log'a yazar. Log'da bu satırların yöntemi "Tampermonkey" görünür. Oturum içinde bir kez gönderilen tweet bir daha gönderilmez.
6. Oturum ya `SURE_DK` dakika dolunca ya da `BITIS_SAATLERI`'ndeki ilk uygun saatte biter. Uygun saat, en az 30 dakika sonraki ilk saattir. Üst üste 3 tur başarısız olursa oturum yine kapanır.

## Çalışan ayarlar

| Ayar | Anlamı | Genel (`x-tarama.yml`) | Türkiye (`x-turkiye.yml`) | Kodda varsayılan |
|---|---|---|---|---|
| zamanlama (cron, UTC) | başlangıç | `0 17 * * *`, yani 20:00 | `5 21`, `30 1`, `0 6`, `30 10`; yani 00:05, 04:30, 09:00, 13:30 | – |
| `timeout-minutes` | GitHub'ın işi kestiği süre | 275 | 300 | – |
| `LISTE_ID` | boşsa ana akış okunur, doluysa bu X listesi | boş | `2130659753722327315` | boş |
| `BITIS_SAATLERI` | oturumun kapanacağı TR saatleri | `00:00` | `04:30,09:00,13:30,18:00` | boş |
| `SURE_DK` | oturumun en uzun süresi (dakika) | 250 | 290 | 240 |
| `ARALIK_DK` | iki tur arası (dakika) | 15 | 15 | 15 |
| `GERI_SAAT` | ilk turda kaç saat geriye inilsin | 21, yani dün 24:00'ten bu yana | 7, yani dün 18:00'den bu yana | 13 |
| `MAX_KAYDIRMA` | ilk turda en fazla kaydırma | 400 | 200 | 150 |
| Tor | `PROXY` = `socks5://127.0.0.1:9050` | açık | açık | – |

Türkiye taraması GitHub'ın 6 saatlik iş sınırına takılmaması için dört parçaya bölünmüştür. Her parça bir sonraki parçanın başladığı saatte kapanır.

## Başlatma (D74, 10.12)
GitHub'ın zamanlı (cron) çalışmaları bu depoda saatlerce gecikiyordu (09.12 20:00 işi 10.12 09:40'ta başladı). İşleri artık news Apps Script'teki `XTetik.js` tam saatinde (±15 dk) GitHub API ile başlatır.
- Variables → `APPS_SCRIPT_TETIK` = `true` olunca cron işi başlatmaz (cron yedek olarak dosyada durur).
- `CALISMA_ARALIGI`: iş bu TR saatleri dışında başlarsa taramadan çıkar (genel `19:30-24:00`, Türkiye `00:00-18:00`). Böylece gecikmiş bir iş ötekiyle çakışmaz.
- news "busy" derse (başka tarayıcı tur atıyor, ör. öteki iş ya da Tampermonkey) iş hata saymaz, `BUSY_BEKLE_DK` (35) dakikaya kadar dakikada bir yeniden sorar.

## Açıklama (özet) sütunu (D74)
Tweet'e bağlı haber kartının başlığı ve açıklaması `summary` olarak gönderilir ve news'te özet sütununa yazılır. Haber başlığı sütununa tweet metni linkler çıkarılmış olarak yazılır. Metin yalnız linkse kartın başlığı kullanılır.

## Tor
Tor **varsayılan olarak açıktır**. Tor olmadan GitHub'ın IP adreslerinden X'e bağlanınca Cloudflare doğrulama sayfası çıkıyor. İş akışı Tor'u `MaxCircuitDirtiness 18000` ayarıyla başlatır. Böylece oturum boyunca aynı çıkış IP'si kullanılır ve hesap tur başına farklı bir ülkeden bağlanmış görünmez.

Tor'u kapatmak için Settings → Secrets and variables → Actions → Variables altında `USE_TOR` = `false` tanımlayın.

## Kurulum
**Secrets** (Settings → Secrets and variables → Actions → New repository secret):

| Ad | Nereden |
|---|---|
| `NEWS_WEBAPP_URL` | news Apps Script → Dağıt → Dağıtımları yönet → Web uygulaması adresi (`…/exec`) |
| `NEWS_WEBHOOK_KEY` | news tablosu menüsü → **Tampermonkey anahtarını göster** |
| `X_AUTH_TOKEN` | @newscenter724 açıkken Chrome → F12 → Application → Cookies → `https://x.com` → `auth_token` |
| `X_CT0` | aynı yerden `ct0` |

Not: Bu çerezler, o tarayıcıda X'ten **çıkış yapılırsa** geçersizleşir. Bunun için @newscenter724'ü ayrı bir Chrome profilinde açık bırakın.

**Elle çalıştırma:** Actions → iş akışını seçin → Run workflow. Günlükte her turda şunlar görünür:
- `X istekleri: …`
- `kaydırma: N · son X saatte M tweet · en eski … ortanca …`
- her hesap için `@hesap: N tweet → M yeni`
- `bu tur N yeni haber · toplam M`

İş başarısız olursa "debug" dosyasında X'in ne gösterdiğini görebilirsiniz.

## Dakika kotası
Depo herkese açık (public) olduğu için GitHub Actions dakikaları sınırsızdır. Depo özel (private) yapılırsa ücretsiz kota ayda 2000 dakika olur. Bu kota günlük yaklaşık 4 + 18 saatlik çalışmaya yetmez.

## D78 (12.12.2026): HTML kodları ve kartsız linkler
- Tweet metni ve haber kartı HTML kodlu gelir; artık çözülür (`S&amp;P 500` → `S&P 500`).
- Tweet'te dış link var ama X haber kartı göndermemişse, makale sayfasının açıklaması (`og:description`, yoksa `description`) okunur ve özet olarak gönderilir. Tur başına en çok `ACIKLAMA_MAKS` (80) sayfa, 8 paralel, sayfa başına 8 sn. x.com, instagram, facebook, tiktok, threads linkleri okunmaz. Kapatmak için iş akışına `ACIKLAMA_OKU: "0"`.
- **Makale linki (14.12.2026):** tweet'te haber linki varsa news'e `x.com/…/status/…` yerine makalenin kendi adresi gider (yönlendirmeler izlenir, `utm_*` gibi izleme parametreleri atılır). Makale sayfası X içinde değil, `PROXY` (Tor, `socks5h`) üzerinden açılır; açılamazsa tweet'teki adres kullanılır. Linksiz tweet'te x.com adresi kalır. Tur başına en çok `ACIKLAMA_MAKS` (150) sayfa, 8 paralel, sayfa başına `MAKALE_SN` (20) sn. Eski davranış için iş akışına `MAKALE_LINKI: "0"`. `requirements.txt`: `requests[socks]`.
- **Neden 1'er 1'er geliyor:** ilk tur `GERI_SAAT` (13) saat geriye `MAX_KAYDIRMA` (150) kez kaydırır ve hepsini toplu gönderir; sonraki turlar `ARALIK_DK` (15) dakikada bir yenileyip yalnız daha önce gönderilmemiş tweet'leri yollar. 15 dakikada bir hesap 1–3 tweet attığı için Log'da satırlar küçük sayılarla görünür.
