"""
X tarayıcı — @newscenter724 hesabının "Takip edilenler" akışını okur,
tweet'leri yazarına göre gruplar ve news tablosunun Apps Script uç noktasına
(doGet/doPost, eski Tampermonkey uç noktası) gönderir. Uç nokta her tweet'i
linkler sekmesindeki kategoriye göre doğru sekmeye, tekrarsız olarak yazar.

Ortam değişkenleri (GitHub Secrets):
  NEWS_WEBAPP_URL   news Apps Script web uygulaması adresi (.../exec)
  NEWS_WEBHOOK_KEY  news menüsündeki "Tampermonkey anahtarını göster" anahtarı
  X_AUTH_TOKEN      @newscenter724 tarayıcı çerezi auth_token
  X_CT0             @newscenter724 tarayıcı çerezi ct0
İsteğe bağlı:
  PROXY             ör. socks5://127.0.0.1:9050 (Tor). Varsayılan: yok
  GERI_SAAT         ilk turda akışta kaç saat geriye inilsin (varsayılan 13)
  MAX_KAYDIRMA      ilk turda en fazla kaç kez kaydırılsın (varsayılan 150)
  SURE_DK           aynı tarayıcı oturumu kaç dakika açık kalsın (varsayılan 240 = 4 saat)
  ARALIK_DK         akış kaç dakikada bir yenilensin (varsayılan 15)
  LISTE_ID          doluysa ana akış yerine bu X listesi okunur (ör. türkiye haber listesi)
  BITIS_SAATLERI    oturumun biteceği TR saatleri; şimdiden en az 30 dk sonraki ilki seçilir
  CALISMA_ARALIGI   ör. "19:30-24:00": iş bu TR saatleri dışında başlarsa taramadan çıkar
                    (GitHub'ın saatlerce geciken zamanlı çalışmaları öteki işle çakışmasın)
  MAKALE_LINKI      "1" (varsayılan): tweet'te haber linki varsa news'e x.com adresi yerine makalenin
                    kendi adresi gider; makale sayfası X içinde değil, Tor (PROXY) üzerinden açılır.
                    "0": eskisi gibi x.com/<hesap>/status/<id>
"""
import html
import json
import os
import random
import re
import sys
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests
from playwright.sync_api import sync_playwright

WEBAPP = os.environ.get("NEWS_WEBAPP_URL", "").strip()
KEY = os.environ.get("NEWS_WEBHOOK_KEY", "").strip()
AUTH = os.environ.get("X_AUTH_TOKEN", "").strip()
CT0 = os.environ.get("X_CT0", "").strip()
PROXY = os.environ.get("PROXY", "").strip()
GERI_SAAT = float(os.environ.get("GERI_SAAT", "13"))      # ilk turda akışta kaç saat geriye inilsin
MAX_KAYDIRMA = int(os.environ.get("MAX_KAYDIRMA", "150"))  # ilk turda en fazla kaydırma
SURE_DK = float(os.environ.get("SURE_DK", "240"))          # oturum ne kadar açık kalsın (dakika)
ARALIK_DK = float(os.environ.get("ARALIK_DK", "15"))       # akış kaç dakikada bir yenilensin
LISTE_ID = os.environ.get("LISTE_ID", "").strip()          # boşsa ana akış (Takip edilenler), doluysa bu X listesi
BITIS_SAATLERI = os.environ.get("BITIS_SAATLERI", "").strip()  # ör. "04:30,09:00,13:30,18:00" (TR saati)
CALISMA_ARALIGI = os.environ.get("CALISMA_ARALIGI", "").strip()  # ör. "19:30-24:00" (TR saati)
BUSY_BEKLE_DK = float(os.environ.get("BUSY_BEKLE_DK", "35"))   # news "busy" derse en çok kaç dk beklensin
OZET_UZUNLUK = 400
URL_RE = re.compile(r"https?://\S+")
# 12.12.2026 (D78): kartı gelmeyen linkli tweet'lerde makalenin açıklaması (og:description) okunur
ACIKLAMA_OKU = os.environ.get("ACIKLAMA_OKU", "1") != "0"
ACIKLAMA_MAKS = int(os.environ.get("ACIKLAMA_MAKS", "150"))  # tur başına en çok kaç sayfa
# 14.12.2026: haber linki makalenin kendi adresi olsun; makale sayfaları Tor üzerinden açılsın
MAKALE_LINKI = os.environ.get("MAKALE_LINKI", "1") != "0"
MAKALE_SN = float(os.environ.get("MAKALE_SN", "20"))          # Tor yavaş: sayfa başına süre
# socks5h: alan adı çözümlemesi de Tor'da yapılır (DNS sızmasın)
_TOR = PROXY.replace("socks5://", "socks5h://", 1) if PROXY.startswith("socks5://") else PROXY
MAKALE_PROXY = {"http": _TOR, "https": _TOR} if _TOR else None
IZ_PARAM = re.compile(r"^(utm_|fbclid$|gclid$|igshid$|mc_|ref$|ref_src$|s$|t$|share$|smid$|cmpid$)", re.I)
ATLA_ALAN = re.compile(r"^https?://(?:[^/]*\.)?(x\.com|twitter\.com|t\.co|instagram\.com|facebook\.com|fb\.watch|tiktok\.com|threads\.net)(/|$)", re.I)
META_RE = [re.compile(p, re.I | re.S) for p in (
    r'<meta[^>]+(?:property|name)=["\'](?:og:description)["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']og:description',
    r'<meta[^>]+(?:property|name)=["\']twitter:description["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+name=["\']description["\'][^>]*content=["\']([^"\']+)',
)]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
_ACIKLAMA_ONBELLEK = {}
TR = timezone(timedelta(hours=3))
CLIENT = "github-" + uuid.uuid4().hex[:8]

TIMELINE_ADLARI = ("HomeLatestTimeline", "HomeTimeline", "ListLatestTweetsTimeline")


# ----------------------------------------------------------------- ayrıştırma

def _kart(r):
    """Tweet'e bağlı haber kartı (link önizlemesi): {title, description, url}; yoksa boş sözlük."""
    leg = ((r.get("card") or {}).get("legacy") or {})
    bv = leg.get("binding_values") or []
    if isinstance(bv, dict):                                   # eski biçim: {anahtar: {string_value}}
        bv = [{"key": k, "value": v} for k, v in bv.items()]
    d = {}
    for b in bv:
        if isinstance(b, dict) and isinstance(b.get("value"), dict) and b["value"].get("string_value"):
            d[b.get("key")] = b["value"]["string_value"]
    return {"title": d.get("title", ""), "description": d.get("description", ""), "url": d.get("card_url", "")}


def baslik_ozet(text, kart):
    """Başlık: tweet metni, içindeki linkler çıkarılmış (boş kalırsa kartın başlığı).
    Özet: kartın açıklaması; yoksa başlıktan farklıysa kartın başlığı."""
    # 12.12.2026 (D78): X metni HTML kodlu gelir ("S&amp;P 500" → "S&P 500")
    text = html.unescape(text or "")
    baslik = " ".join(URL_RE.sub(" ", text).split()).strip(" -–—|:·")
    kb = " ".join(html.unescape(kart.get("title") or "").split())
    ka = " ".join(html.unescape(kart.get("description") or "").split())
    if not baslik:
        baslik = kb or " ".join((text or "").split())
    norm = lambda x: re.sub(r"\W+", " ", x.lower()).strip()
    ozet = ka
    if not ozet and kb and norm(kb) not in norm(baslik):
        ozet = kb
    elif ozet and kb and norm(kb) not in norm(baslik) and norm(kb) not in norm(ozet):
        ozet = kb + ". " + ozet                                 # kart başlığı tweet'te yoksa özetin başına
    if norm(ozet) == norm(baslik):
        ozet = ""
    return baslik, ozet[:OZET_UZUNLUK]


def _tweet_coz(r):
    """tweet_results.result düğümünden {id, user, text, date} çıkarır; olmazsa None."""
    if not isinstance(r, dict):
        return None
    if r.get("__typename") == "TweetWithVisibilityResults":
        r = r.get("tweet") or {}
    leg = r.get("legacy") or {}
    tid = leg.get("id_str") or r.get("rest_id")
    if not tid or not leg.get("created_at"):
        return None
    if leg.get("retweeted_status_result"):          # retweet: kendi haberi değil, atla
        return None
    ur = (((r.get("core") or {}).get("user_results") or {}).get("result") or {})
    user = (ur.get("core") or {}).get("screen_name") or (ur.get("legacy") or {}).get("screen_name")
    if not user:
        return None
    note = (((r.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {})
    text = note.get("text") or leg.get("full_text") or ""
    # t.co kısaltmalarını gerçek adresle değiştir, medya linkini sil
    ent = leg.get("entities") or {}
    for u in ent.get("urls") or []:
        if u.get("url") and u.get("expanded_url"):
            text = text.replace(u["url"], u["expanded_url"])
    for m in ent.get("media") or []:
        if m.get("url"):
            text = text.replace(m["url"], "")
    try:
        d = parsedate_to_datetime(leg["created_at"])
    except Exception:
        return None
    kart = _kart(r)
    baslik, ozet = baslik_ozet(text, kart)
    dis = [u.get("expanded_url") for u in (ent.get("urls") or []) if u.get("expanded_url") and not ATLA_ALAN.match(u["expanded_url"])]
    return {
        "id": tid,
        "user": user,
        "text": baslik,
        "summary": ozet,
        "dis_link": (kart.get("url") if kart.get("url") and not ATLA_ALAN.match(kart["url"]) else "") or (dis[0] if dis else ""),
        "date": d,
        "reply": bool(leg.get("in_reply_to_status_id_str")),
    }


def tweetleri_bul(veri, out):
    """JSON içinde gezinip her tweet_results.result düğümünü out sözlüğüne ekler."""
    if isinstance(veri, dict):
        tr = veri.get("tweet_results")
        if isinstance(tr, dict):
            t = _tweet_coz(tr.get("result"))
            if t:
                out[t["id"]] = t
        for v in veri.values():
            tweetleri_bul(v, out)
    elif isinstance(veri, list):
        for v in veri:
            tweetleri_bul(v, out)


# ----------------------------------------------------------------- news uç noktası

def news_hesaplar():
    """Takipteki hesaplar. news başka bir tarayıcı tur atarken "busy" der (TOUR_LOCK, ör. öteki iş ya da
    Tampermonkey): o zaman hata saymadan dakikada bir yeniden sorar, en çok BUSY_BEKLE_DK."""
    son = time.time() + BUSY_BEKLE_DK * 60
    while True:
        r = requests.get(WEBAPP, params={"action": "accounts", "key": KEY, "client": CLIENT}, timeout=120)
        try:
            j = r.json()
        except ValueError:
            raise RuntimeError(f"news uç noktası JSON vermedi (HTTP {r.status_code}): {r.text[:200]!r}")
        if j.get("ok"):
            return {a["user"].lower(): a for a in j["accounts"]}
        if j.get("error") == "busy" and time.time() < son:
            print("  news meşgul (başka tarayıcı tur atıyor); 1 dk sonra yeniden")
            time.sleep(60)
            continue
        raise RuntimeError("news uç noktası: " + str(j.get("error")))


def news_gonder(hesap, items=None, hata=None):
    body = {"key": KEY, "client": CLIENT, "account": hesap}
    if hata:
        body["error"] = hata
    else:
        body["items"] = items
    for deneme in range(3):
        try:
            r = requests.post(WEBAPP, data=json.dumps(body),
                              headers={"Content-Type": "application/json"}, timeout=180)
            return r.json()
        except Exception as e:
            if deneme == 2:
                print(f"  ! {hesap}: gönderilemedi ({e})")
                return {"ok": False}
            time.sleep(5)


def news_bitti():
    try:
        requests.get(WEBAPP, params={"action": "done", "key": KEY, "client": CLIENT}, timeout=120)
    except Exception:
        pass


# ----------------------------------------------------------------- tarayıcı

DOM_JS = r"""
() => [...document.querySelectorAll('article[data-testid="tweet"]')].map(a => {
  const t = a.querySelector('a[href*="/status/"] time');
  const link = t ? t.closest('a').getAttribute('href') : null;
  const txt = a.querySelector('[data-testid="tweetText"]');
  return {
    link: link,
    date: t ? t.getAttribute('datetime') : null,
    text: txt ? txt.innerText : '',
    social: !!a.querySelector('[data-testid="socialContext"]'),
  };
})
"""


def dom_topla(page, bulunan):
    """Ağ yanıtı yakalanamazsa yedek: ekrandaki tweet kartlarını okur."""
    try:
        kartlar = page.evaluate(DOM_JS)
    except Exception:
        return 0
    n = 0
    for k in kartlar:
        if not k.get("link") or not k.get("date") or k.get("social"):   # social: retweet / sabit
            continue
        parca = k["link"].strip("/").split("/")          # kullanici/status/123
        if len(parca) < 3 or parca[1] != "status":
            continue
        tid = parca[2]
        if tid in bulunan:
            continue
        try:
            d = datetime.fromisoformat(k["date"].replace("Z", "+00:00"))
        except Exception:
            continue
        baslik, _ = baslik_ozet(k["text"] or "", {})
        dis = [u for u in URL_RE.findall(k["text"] or "") if not ATLA_ALAN.match(u)]
        bulunan[tid] = {"id": tid, "user": parca[0], "text": baslik, "summary": "",
                        "dis_link": dis[0] if dis else "", "date": d, "reply": False}
        n += 1
    return n



class Oturum:
    """Tek tarayıcı, tek giriş: SURE_DK boyunca açık kalır, ARALIK_DK'da bir akışı yeniler."""

    def __init__(self, p):
        launch = {"headless": True}
        if PROXY:
            launch["proxy"] = {"server": PROXY}
        self.browser = p.chromium.launch(**launch)
        self.ctx = self.browser.new_context(locale="tr-TR", timezone_id="Europe/Istanbul",
                                            viewport={"width": 1280, "height": 1600})
        self.ctx.add_cookies([
            {"name": "auth_token", "value": AUTH, "domain": ".x.com", "path": "/", "secure": True, "httpOnly": True},
            {"name": "ct0", "value": CT0, "domain": ".x.com", "path": "/", "secure": True},
        ])
        self.page = self.ctx.new_page()
        self.bulunan = {}
        self.graphql = defaultdict(int)
        self.page.on("response", self._yanit)

    def _yanit(self, resp):
        if "/graphql/" in resp.url:
            ad = resp.url.split("?")[0].rsplit("/", 1)[-1]
            self.graphql[f"{ad}:{resp.status}"] += 1
        if not any(a in resp.url for a in TIMELINE_ADLARI):
            return
        try:
            tweetleri_bul(resp.json(), self.bulunan)
        except Exception as e:
            print("  ! akış yanıtı okunamadı:", e)

    def kapat(self):
        try:
            self.browser.close()
        except Exception:
            pass

    def _giris_kontrol(self):
        u = self.page.url
        if "/login" in u or "/i/flow" in u or "/account/access" in u:
            raise RuntimeError("X oturumu açılmadı (adres: %s). Çerezler eskimiş ya da hesap doğrulama istiyor." % u)
        try:
            govde = self.page.inner_text("body")[:400]
        except Exception:
            govde = ""
        if "Güvenlik doğrulaması" in govde or "Verify you are human" in govde or "Gerçek kişi" in govde:
            raise RuntimeError("Cloudflare doğrulama sayfası çıktı")

    def tur(self, geri_saat, max_kaydirma, ilk):
        """Akışı yükler, geri_saat kadar geriye iner; bu turda bulunan tweet'leri döner."""
        self.bulunan = {}
        self.graphql.clear()
        sinir = datetime.now(timezone.utc) - timedelta(hours=geri_saat)
        if ilk:
            hedef = f"https://x.com/i/lists/{LISTE_ID}" if LISTE_ID else "https://x.com/home"
            self.page.goto(hedef, wait_until="domcontentloaded", timeout=120_000)
        else:
            self.page.reload(wait_until="domcontentloaded", timeout=120_000)
        try:
            self.page.wait_for_selector('[data-testid="primaryColumn"]', timeout=60_000)
        except Exception:
            pass
        self.page.wait_for_timeout(3000)
        self._giris_kontrol()

        # "Takip edilenler" (kronolojik) sekmesi; seçiliyse dokunma (liste sayfasında gerekmez)
        try:
            if LISTE_ID:
                raise StopIteration
            sekmeler = self.page.get_by_role("tab")
            if sekmeler.count() >= 2 and sekmeler.nth(1).get_attribute("aria-selected") != "true":
                sekmeler.nth(1).click()
                self.page.wait_for_timeout(4000)
        except (Exception, StopIteration):
            pass

        dom_say = dom_topla(self.page, self.bulunan)
        bos_tur = 0
        eski_sayfa = 0
        for i in range(max_kaydirma):
            once = len(self.bulunan)
            self.page.mouse.wheel(0, random.randint(2000, 3000))
            self.page.wait_for_timeout(random.randint(3000, 5000))
            dom_say += dom_topla(self.page, self.bulunan)
            if i == 4 and not self.bulunan:
                break
            if len(self.bulunan) == once:
                bos_tur += 1
                if bos_tur in (3, 6):
                    self.page.mouse.wheel(0, -1500)
                    self.page.wait_for_timeout(2000)
                if bos_tur >= 8:
                    print(f"  akış {i + 1}. kaydırmada durdu (yeni tweet yüklenmiyor)")
                    break
            else:
                bos_tur = 0
            # 10.12: durma ölçütü bu kaydırmada GELEN tweetlerin en yenisi. Eskiden tüm bulunanların en eskisine
            # bakılıyordu; akıştaki tek bir eski tweet (alıntı / reklam / sabit, ör. 14.10) ilk 3 kaydırmada turu
            # bitiriyordu → her turda yalnız ilk sayfa (~35 tweet) okunuyordu.
            yeniler = list(self.bulunan.values())[once:]
            if yeniler and i >= 2 and max(t["date"] for t in yeniler) < sinir:
                eski_sayfa += 1
                if eski_sayfa >= 2:
                    break
            else:
                eski_sayfa = 0

        print(f"  X istekleri: {dict(self.graphql) or 'YOK'} | ekrandan: {dom_say}")
        if self.bulunan:
            tarihler = sorted(t["date"] for t in self.bulunan.values())
            tr = timezone(timedelta(hours=3))
            sinirda = sum(1 for d in tarihler if d >= sinir)
            print(f"  kaydırma: {i + 1} · son {geri_saat:g} saatte {sinirda} tweet · "
                  f"en eski {tarihler[0].astimezone(tr):%d.%m %H:%M}, ortanca {tarihler[len(tarihler)//2].astimezone(tr):%d.%m %H:%M}")
        else:
            try:
                print("  sayfa metni:", self.page.inner_text("body")[:500].replace("\n", " | "))
            except Exception:
                pass
            self.page.screenshot(path="debug.png", full_page=True)
        self.page.mouse.wheel(0, -200000)          # bir sonraki tur için başa dön
        return list(self.bulunan.values())


def temiz_link(url):
    """İzleme parametrelerini (utm_*, fbclid…) ve #… kısmını atar: aynı makale news'te tek satır olsun."""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    try:
        u = urlsplit(url)
        q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not IZ_PARAM.match(k)]
        return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ""))
    except Exception:
        return url


def aciklama_oku(url):
    """Makale sayfasını Tor (PROXY) üzerinden açar. Döner: (açıklama, son adres).
    Açıklama og:description / description ('' olabilir); son adres yönlendirmelerden sonraki makale adresi
    (açılamazsa ''). Hata vermez."""
    if url in _ACIKLAMA_ONBELLEK:
        return _ACIKLAMA_ONBELLEK[url]
    sonuc, son = "", ""
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "tr,en;q=0.8"}, timeout=MAKALE_SN,
                         stream=True, allow_redirects=True, proxies=MAKALE_PROXY)
        if r.status_code < 400:
            son = r.url
            if "html" in (r.headers.get("content-type") or "html"):
                ham = r.raw.read(300000, decode_content=True).decode(r.encoding or "utf-8", "ignore")
                for rx in META_RE:
                    m = rx.search(ham)
                    if m:
                        sonuc = " ".join(html.unescape(m.group(1)).split())
                        break
        r.close()
    except Exception:
        pass
    _ACIKLAMA_ONBELLEK[url] = (sonuc, son)
    return sonuc, son


def aciklamalari_tamamla(ts):
    """Dış linkli tweet'lerin makale sayfasını Tor üzerinden açar (paralel, sınırlı):
    özeti boşsa makalenin açıklamasını yazar; MAKALE_LINKI açıksa makalenin son adresini "makale" alanına koyar."""
    if not (ACIKLAMA_OKU or MAKALE_LINKI):
        return 0
    adaylar = [t for t in ts if t.get("dis_link") and (MAKALE_LINKI or not t.get("summary"))][:ACIKLAMA_MAKS]
    if not adaylar:
        return 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        sonuc = list(ex.map(lambda t: aciklama_oku(t["dis_link"]), adaylar))
    n = acilan = 0
    norm = lambda x: re.sub(r"\W+", " ", x.lower()).strip()
    for t, (a, son) in zip(adaylar, sonuc):
        if MAKALE_LINKI:
            # sayfa Tor'dan açılamadıysa yine de tweet'teki makale adresi kullanılır (x.com'a dönülmez)
            t["makale"] = temiz_link(son or t["dis_link"])
            acilan += bool(son)
        if ACIKLAMA_OKU and not t.get("summary") and a and norm(a) != norm(t["text"]) and norm(a) not in norm(t["text"]):
            t["summary"] = a[:OZET_UZUNLUK]
            n += 1
    print(f"  makale sayfası (Tor{'' if MAKALE_PROXY else ' YOK, doğrudan'}): {acilan}/{len(adaylar)} açıldı · "
          f"özet eklendi: {n}")
    return n


def gonder(tweetler, gonderilen):
    """Takipteki hesapların yeni tweet'lerini news'e yollar. Eklenen sayısını döner."""
    hesaplar = news_hesaplar()
    gruplar, bilinmeyen = defaultdict(list), defaultdict(int)
    for t in tweetler:
        if t["id"] in gonderilen:
            continue
        k = t["user"].lower()
        if k not in hesaplar:
            bilinmeyen[t["user"]] += 1
            continue
        if t["reply"] or not t["text"]:
            continue
        gruplar[hesaplar[k]["user"]].append(t)

    aciklamalari_tamamla([t for ts in gruplar.values() for t in ts])   # D78
    toplam = 0
    for hesap, ts in sorted(gruplar.items()):
        items = [{"title": t["text"], "summary": t.get("summary", ""),
                  # 14.12.2026: haber linki makalenin kendisi; linksiz tweet'te x.com adresi
                  "link": t.get("makale") or f"https://x.com/{t['user']}/status/{t['id']}",
                  "date": t["date"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z")} for t in ts]
        j = news_gonder(hesap, items=items) or {}
        if j.get("ok"):
            gonderilen.update(t["id"] for t in ts)
        eklenen = j.get("added", 0) or 0
        toplam += eklenen
        print(f"    @{hesap}: {len(items)} tweet → {eklenen} yeni")
    news_bitti()
    if bilinmeyen:
        print("  linkler'de olmayan (atlandı):",
              ", ".join(f"@{u}({n})" for u, n in sorted(bilinmeyen.items(), key=lambda x: -x[1])[:15]))
    return toplam


def oturum_bitisi():
    """SURE_DK'yı üst sınır alır; BITIS_SAATLERI verilmişse en az 30 dk sonraki ilk saatte biter."""
    simdi = datetime.now(TR)
    ust = simdi + timedelta(minutes=SURE_DK)
    adaylar = []
    for hm in filter(None, (x.strip() for x in BITIS_SAATLERI.split(","))):
        h, m = map(int, hm.split(":"))
        t = simdi.replace(hour=h % 24, minute=m, second=0, microsecond=0)
        if t <= simdi + timedelta(minutes=30):
            t += timedelta(days=1)
        adaylar.append(t)
    bitis = min([ust] + adaylar)
    return bitis.timestamp()


def pencere_disi():
    """CALISMA_ARALIGI verilmişse ve şimdi (TR) bu aralıkta değilse açıklama döner; içindeyse None."""
    if not CALISMA_ARALIGI:
        return None
    a, b = [x.strip() for x in CALISMA_ARALIGI.split("-")]
    dk = lambda hm: int(hm.split(":")[0]) * 60 + int(hm.split(":")[1])
    s = datetime.now(TR)
    simdi, bas, bit = s.hour * 60 + s.minute, dk(a), dk(b)
    icinde = bas <= simdi < bit if bas < bit else (simdi >= bas or simdi < bit)
    return None if icinde else f"şimdi {s:%H:%M} TR, çalışma aralığı {CALISMA_ARALIGI}"


def main():
    disari = pencere_disi()
    if disari:
        print(f"Çalışma aralığı dışında başladı ({disari}); tarama yapılmadan çıkılıyor.")
        return
    eksik = [k for k, v in {"NEWS_WEBAPP_URL": WEBAPP, "NEWS_WEBHOOK_KEY": KEY,
                            "X_AUTH_TOKEN": AUTH, "X_CT0": CT0}.items() if not v]
    if eksik:
        sys.exit("Eksik secret: " + ", ".join(eksik))

    print(f"news: {len(news_hesaplar())} X hesabı takipte")
    news_bitti()
    bitis = oturum_bitisi()
    print(f"hedef: {'X listesi ' + LISTE_ID if LISTE_ID else 'ana akış (Takip edilenler)'} · "
          f"oturum bitişi {datetime.fromtimestamp(bitis, TR):%H:%M} TR")
    gonderilen, genel, hata_ust_uste, tur_no, basarili = set(), 0, 0, 0, 0

    with sync_playwright() as p:
        ot = Oturum(p)
        try:
            while True:
                tur_no += 1
                ilk = tur_no == 1
                baslangic = time.time()
                saat = datetime.now(TR).strftime("%H:%M")
                print(f"\n=== {tur_no}. tur · {saat} TR ===")
                try:
                    geri = GERI_SAAT if ilk or basarili == 0 else max(1.0, ARALIK_DK * 3 / 60)
                    tweetler = ot.tur(geri, MAX_KAYDIRMA if ilk else 40, ilk=ilk or basarili == 0)
                    print(f"  akış: {len(tweetler)} tweet okundu")
                    if tweetler:
                        n = gonder(tweetler, gonderilen)
                        genel += n
                        basarili += 1
                        print(f"  bu tur {n} yeni haber · toplam {genel}")
                        hata_ust_uste = 0
                    else:
                        hata_ust_uste += 1
                except Exception as e:
                    hata_ust_uste += 1
                    print("  HATA:", e)
                    try:
                        ot.page.screenshot(path="debug.png", full_page=True)
                    except Exception:
                        pass
                if hata_ust_uste >= 3:
                    print("\n3 tur üst üste başarısız: oturum kapatılıyor.")
                    break
                kalan = bitis - time.time()
                if kalan < 60:
                    break
                bekle = min(kalan, max(60, ARALIK_DK * 60 - (time.time() - baslangic)))
                print(f"  sonraki tur {bekle / 60:.0f} dk sonra")
                time.sleep(bekle)
        finally:
            ot.kapat()

    print(f"\nOTURUM BİTTİ: {tur_no} tur, {basarili} başarılı, toplam {genel} yeni haber.")
    if basarili == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
