# x-tarayici

@newscenter724 hesabının **Takip edilenler** akışını saatte bir okur. Tweet'leri news tablosundaki (`linkler` sekmesi) kategoriye göre ilgili ülke sekmesine yazar. Tampermonkey'in yerine geçer: news Apps Script'teki aynı `doGet`/`doPost` uç noktasını kullanır, Apps Script'te değişiklik gerekmez.

## Nasıl çalışır
1. news uç noktasından takip edilecek X hesaplarının listesini alır (`linkler` sekmesinde RSS sütunu boş olan X satırları).
2. Playwright ile, @newscenter724 çerezleriyle `x.com/home` → **Takip edilenler** sekmesini açar. Son 3 saate inene kadar aşağı kaydırır.
3. Tweet'leri sayfanın kendi ağ yanıtlarından okur. Retweet ve yanıtlar atlanır, t.co linkleri açılır.
4. Her hesabın tweet'lerini `doPost` ile gönderir. Uç nokta tekrarları ayıklar ve ilgili sekmeye, Özet'e ve Log'a yazar.

## Kurulum
**Secrets** (Settings → Secrets and variables → Actions → New repository secret):

| Ad | Nereden |
|---|---|
| `NEWS_WEBAPP_URL` | news Apps Script → Dağıt → Dağıtımları yönet → Web uygulaması adresi (`…/exec`) |
| `NEWS_WEBHOOK_KEY` | news tablosu menüsü → **Tampermonkey anahtarını göster** |
| `X_AUTH_TOKEN` | @newscenter724 açıkken Chrome → F12 → Application → Cookies → `https://x.com` → `auth_token` |
| `X_CT0` | aynı yerden `ct0` |

Not: Bu çerezler, o tarayıcıda X'ten **çıkış yapılırsa** geçersizleşir. Bunun için @newscenter724'ü ayrı bir Chrome profilinde açık bırakın.

**Deneme:** Actions → X tarama → Run workflow. Günlükte her hesap için `@hesap: N tweet → M yeni` satırları görünür. Hata olursa "debug-ekran" dosyasında X'in ne gösterdiğini görebilirsiniz.

## İsteğe bağlı Tor
Variables → `USE_TOR` = `true`. **Önerilmez**: Giriş yapılmış hesap her saat farklı bir ülkeden bağlanmış görünür. X bu durumda hesabı doğrulamaya alır ya da kilitler.

## Ayarlar (ortam değişkeni)
- `GERI_SAAT` (3): akışta kaç saat geriye inilsin
- `MAX_KAYDIRMA` (40): en fazla kaydırma sayısı

## Dakika kotası
Depo özel (private) ise ücretsiz kota ayda 2000 dakika. Bir çalışma Chromium önbellekteyken yaklaşık 1,5–2 dakika sürer. Saatlik çalışma ayda 1100–1450 dakika eder.
