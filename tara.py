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
  GERI_SAAT         akışta kaç saat geriye inilsin (varsayılan 3)
  MAX_KAYDIRMA      en fazla kaç kez aşağı kaydırılsın (varsayılan 40)
"""
import json
import os
import random
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests
from playwright.sync_api import sync_playwright

WEBAPP = os.environ.get("NEWS_WEBAPP_URL", "").strip()
KEY = os.environ.get("NEWS_WEBHOOK_KEY", "").strip()
AUTH = os.environ.get("X_AUTH_TOKEN", "").strip()
CT0 = os.environ.get("X_CT0", "").strip()
PROXY = os.environ.get("PROXY", "").strip()
GERI_SAAT = float(os.environ.get("GERI_SAAT", "3"))
MAX_KAYDIRMA = int(os.environ.get("MAX_KAYDIRMA", "40"))
CLIENT = "github-" + uuid.uuid4().hex[:8]

TIMELINE_ADLARI = ("HomeLatestTimeline", "HomeTimeline")


# ----------------------------------------------------------------- ayrıştırma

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
    return {
        "id": tid,
        "user": user,
        "text": " ".join(text.split()),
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
    r = requests.get(WEBAPP, params={"action": "accounts", "key": KEY, "client": CLIENT}, timeout=120)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError("news uç noktası: " + str(j.get("error")))
    return {a["user"].lower(): a for a in j["accounts"]}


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

def akisi_oku():
    bulunan = {}
    sinir = datetime.now(timezone.utc) - timedelta(hours=GERI_SAAT)

    def yanit(resp):
        if not any(a in resp.url for a in TIMELINE_ADLARI):
            return
        try:
            tweetleri_bul(resp.json(), bulunan)
        except Exception:
            pass

    with sync_playwright() as p:
        launch = {"headless": True}
        if PROXY:
            launch["proxy"] = {"server": PROXY}
        browser = p.chromium.launch(**launch)
        ctx = browser.new_context(locale="tr-TR", timezone_id="Europe/Istanbul",
                                  viewport={"width": 1280, "height": 1600})
        ctx.add_cookies([
            {"name": "auth_token", "value": AUTH, "domain": ".x.com", "path": "/", "secure": True, "httpOnly": True},
            {"name": "ct0", "value": CT0, "domain": ".x.com", "path": "/", "secure": True},
        ])
        page = ctx.new_page()
        page.on("response", yanit)

        page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=90_000)
        try:
            page.wait_for_selector('[data-testid="primaryColumn"]', timeout=45_000)
        except Exception:
            pass
        if "/login" in page.url or "/i/flow" in page.url or "/account/access" in page.url:
            page.screenshot(path="debug.png", full_page=True)
            browser.close()
            raise RuntimeError("X oturumu açılmadı (adres: %s). Çerezler eskimiş ya da hesap doğrulama istiyor." % page.url)

        # "Takip edilenler" sekmesi: kronolojik akış (HomeLatestTimeline)
        try:
            sekmeler = page.get_by_role("tab")
            if sekmeler.count() >= 2:
                sekmeler.nth(1).click()
                page.wait_for_timeout(4000)
        except Exception:
            pass

        for i in range(MAX_KAYDIRMA):
            page.mouse.wheel(0, random.randint(2500, 3500))
            page.wait_for_timeout(random.randint(1800, 3000))
            if bulunan:
                en_eski = min(t["date"] for t in bulunan.values())
                if en_eski < sinir and i >= 3:
                    break

        if not bulunan:
            page.screenshot(path="debug.png", full_page=True)
        browser.close()
    return list(bulunan.values())


# ----------------------------------------------------------------- ana akış

def main():
    eksik = [k for k, v in {"NEWS_WEBAPP_URL": WEBAPP, "NEWS_WEBHOOK_KEY": KEY,
                            "X_AUTH_TOKEN": AUTH, "X_CT0": CT0}.items() if not v]
    if eksik:
        sys.exit("Eksik secret: " + ", ".join(eksik))

    hesaplar = news_hesaplar()
    print(f"news: {len(hesaplar)} X hesabı takipte")

    try:
        tweetler = akisi_oku()
    except Exception as e:
        print("HATA:", e)
        news_bitti()
        sys.exit(1)

    print(f"akış: {len(tweetler)} tweet okundu")
    if not tweetler:
        news_bitti()
        sys.exit("Akıştan hiç tweet gelmedi (debug.png'ye bakın).")

    gruplar = defaultdict(list)
    bilinmeyen = defaultdict(int)
    for t in tweetler:
        k = t["user"].lower()
        if k not in hesaplar:
            bilinmeyen[t["user"]] += 1
            continue
        if t["reply"] or not t["text"]:
            continue
        gruplar[hesaplar[k]["user"]].append({
            "title": t["text"],
            "link": f"https://x.com/{t['user']}/status/{t['id']}",
            "date": t["date"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        })

    toplam = 0
    for hesap, items in sorted(gruplar.items()):
        j = news_gonder(hesap, items=items)
        eklenen = j.get("added", 0) if j else 0
        toplam += eklenen or 0
        print(f"  @{hesap}: {len(items)} tweet → {eklenen} yeni")

    news_bitti()
    print(f"TOPLAM: {toplam} yeni haber eklendi, {len(gruplar)} hesaptan")
    if bilinmeyen:
        print("linkler sekmesinde olmayan (atlandı):",
              ", ".join(f"@{u}({n})" for u, n in sorted(bilinmeyen.items(), key=lambda x: -x[1])[:20]))
    takipte_olmayan = sorted(a["user"] for k, a in hesaplar.items() if k not in {t["user"].lower() for t in tweetler})
    if takipte_olmayan:
        print(f"Bu turda akışta görünmeyen {len(takipte_olmayan)} hesap (newscenter724 takip ediyor mu?):",
              ", ".join(takipte_olmayan[:40]))


if __name__ == "__main__":
    main()
