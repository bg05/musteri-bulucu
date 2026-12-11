import streamlit as st
import requests
import re
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from supabase import create_client, Client
from google import genai
import pandas as pdimport streamlit as st
import requests
import re
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from supabase import create_client, Client
from google import genai
import pandas as pd

# ==========================================
# 1. API ANAHTARLARI VE VERİTABANI BAĞLANTISI
# ==========================================
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
SERPER_KEYS_RAW = st.secrets["SERPER_API_KEY"]
SERPER_KEYS = [k.strip() for k in SERPER_KEYS_RAW.split(",") if k.strip()]
GIRIS_SIFRESI = "123456"

st.set_page_config(page_title="AI Firma Bulucu & CRM", layout="wide", page_icon="🏢")

if "giris_yapildi" not in st.session_state:
    st.session_state["giris_yapildi"] = False

if not st.session_state["giris_yapildi"]:
    st.title("🔒 Firma CRM Girişi")
    sifre = st.text_input("Uygulama Şifresini Girin:", type="password")
    if st.button("Giriş Yap"):
        if sifre == GIRIS_SIFRESI:
            st.session_state["giris_yapildi"] = True
            st.rerun()
        else:
            st.error("Hatalı şifre!")
    st.stop()

@st.cache_resource
def init_clients():
    sb: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
    ai_client = genai.Client(api_key=GEMINI_API_KEY)
    return sb, ai_client

try:
    supabase, gemini_client = init_clients()
except Exception:
    st.error("API anahtarlarını kontrol edin! Bağlantı kurulamadı.")
    st.stop()

##########   2. parca   #########
# ==========================================
# 2. TÜRKİYE 81 İL, İLÇE VE MAHALLE VERİTABANI
# ==========================================
def ascii_normalize(metin):
    """Ç/C, İ/I/ı, Ş/S, Ğ/G, Ü/U, Ö/O ve noktalama farklarını tamamen eşitler."""
    if not metin:
        return ""
    degisim = {
        "İ": "i", "I": "i", "ı": "i",
        "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g",
        "Ü": "u", "ü": "u", "Ö": "o", "ö": "o", "Ç": "c", "ç": "c"
    }
    sonuc = str(metin)
    for k, v in degisim.items():
        sonuc = sonuc.replace(k, v)
    sonuc = re.sub(r"[^a-z0-9\s]", " ", sonuc.lower())
    return re.sub(r"\s+", " ", sonuc).strip()

def tr_capitalize(metin):
    if not metin:
        return "Diğer"
    kelimeler = metin.strip().split()
    duzeltilmis = []
    for k in kelimeler:
        ilk = k[0].replace("i", "İ").replace("ı", "I").upper()
        geri = k[1:].replace("İ", "i").replace("I", "ı").lower()
        duzeltilmis.append(ilk + geri)
    return " ".join(duzeltilmis)

@st.cache_data(ttl=86400)
def turkiye_tum_il_ilceler():
    try:
        url = "https://turkiyeapi." + "dev/api/v1/provinces"
        resp = requests.get(url, timeout=8)
        if resp.status_code == 200:
            data = resp.json().get("data", [])
            sozluk = {}
            ilce_id_haritasi = {}
            for il_obj in data:
                il_adi = tr_capitalize(il_obj["name"])
                ilceler = []
                for d in il_obj.get("districts", []):
                    d_adi = tr_capitalize(d["name"])
                    ilceler.append(d_adi)
                    ilce_id_haritasi[f"{il_adi}_{d_adi}"] = d["id"]
                sozluk[il_adi] = sorted(ilceler)
            if sozluk:
                return sozluk, ilce_id_haritasi
    except Exception:
        pass
    return {
        "İstanbul": ["Kartal", "Pendik", "Tuzla", "Ümraniye", "Kadıköy", "Maltepe", "Başakşehir", "Esenyurt"],
        "Kayseri": ["Melikgazi", "Kocasinan", "Talas", "Hacılar", "İncesu", "Develi", "Yahyalı"]
    }, {}

TR_SEHIRLER, TR_ILCE_IDLER = turkiye_tum_il_ilceler()

@st.cache_data(ttl=86400)
def ilce_semtlerini_getir(il_adi, ilce_adi):
    if not il_adi or not ilce_adi or ilce_adi.startswith("Tüm İlçeler"):
        return []
    ilce_id = TR_ILCE_IDLER.get(f"{il_adi}_{ilce_adi}")
    if ilce_id:
        try:
            url = f"https://turkiyeapi." + f"dev/api/v1/districts/{ilce_id}"
            resp = requests.get(url, timeout=8)
            if resp.status_code == 200:
                mahalleler = resp.json().get("data", {}).get("neighborhoods", [])
                temiz_liste = sorted(list(set([
                    tr_capitalize(m["name"].replace("Mahallesi", "").replace("MAHALLESİ", "").strip()) 
                    for m in mahalleler if m.get("name")
                ])))
                if temiz_liste:
                    return temiz_liste
        except Exception:
            pass
    try:
        prompt = f"Türkiye {il_adi} ili {ilce_adi} ilçesinin tüm mahallelerini ve semtlerini alfabetik olarak sadece virgülle ayırarak yaz."
        res = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
        return sorted(list(set([tr_capitalize(x.strip().replace("Mahallesi", "").strip()) for x in res.text.split(",") if x.strip()])))
    except Exception:
        return []

##################  3. asagıdaki  #####################
def mesafe_hesapla_km(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return 9999.0
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def yakin_firmalari_kumele(firmalar, max_km=3.0):
    n = len(firmalar)
    ziyaret_edildi = [False] * n
    gruplar = []
    for i in range(n):
        if ziyaret_edildi[i]:
            continue
        grup = []
        kuyruk = [i]
        ziyaret_edildi[i] = True
        while kuyruk:
            curr = kuyruk.pop(0)
            grup.append(firmalar[curr])
            lat1, lon1 = firmalar[curr].get("enlem"), firmalar[curr].get("boylam")
            if lat1 is not None and lon1 is not None:
                for j in range(n):
                    if not ziyaret_edildi[j]:
                        lat2, lon2 = firmalar[j].get("enlem"), firmalar[j].get("boylam")
                        if lat2 is not None and lon2 is not None:
                            if mesafe_hesapla_km(lat1, lon1, lat2, lon2) <= max_km:
                                ziyaret_edildi[j] = True
                                kuyruk.append(j)
        gruplar.append(grup)
    return gruplar

def esnek_bolge_dogrula(adres, baslik, hedef_il, hedef_ilce, hedef_semt, semt_listesi, ozel_eslesme=False):
    """
    Nokta, taksim, posta kodu, Ç/C ve İ/I fark etmeksizin metnin tamamını kontrol eder.
    Başka şehre veya farklı semte taşmayı engeller ama yazım hatası olan kayıtları asla kaçırmaz.
    """
    tam_metin = ascii_normalize(f"{adres} {baslik}")
    norm_adres = ascii_normalize(adres)
    norm_il = ascii_normalize(hedef_il)
    norm_ilce = ascii_normalize(hedef_ilce) if not hedef_ilce.startswith("Tüm İlçeler") else ""
    norm_semt = ascii_normalize(hedef_semt) if (hedef_semt and hedef_semt != "Tüm Semtler") else ""

    # 1. Başka bir şehir adı geçiyor mu kontrol et (Örn: Kayseri ararken İstanbul veya Ankara adresi gelmişse ele)
    for diger_il in TR_SEHIRLER.keys():
        d_il_norm = ascii_normalize(diger_il)
        if d_il_norm != norm_il and len(d_il_norm) > 3:
            if re.search(rf"\b{re.escape(d_il_norm)}\b", norm_adres[-35:]):
                return False, ""

    # 2. Hedef il veya ilçe metinde geçiyor mu? (Özel isim eşleşmesi değilse il veya ilçe mutlaka bulunmalı)
    if not ozel_eslesme:
        if norm_il not in tam_metin and (not norm_ilce or norm_ilce not in tam_metin):
            return False, ""

    # 3. İlçe tespiti ve başka ilçeye taşma kontrolü
    tespit_ilce = hedef_ilce if norm_ilce else "Merkez"
    if norm_ilce:
        baska_ilce_bulundu = False
        for ic in TR_SEHIRLER.get(hedef_il, []):
            ic_norm = ascii_normalize(ic)
            if ic_norm != norm_ilce and len(ic_norm) > 3:
                if re.search(rf"\b{re.escape(ic_norm)}\b", norm_adres[-35:]):
                    baska_ilce_bulundu = True
                    break
        if baska_ilce_bulundu and norm_ilce not in norm_adres:
            return False, ""
    else:
        for ic in TR_SEHIRLER.get(hedef_il, []):
            if re.search(rf"\b{re.escape(ascii_normalize(ic))}\b", norm_adres):
                tespit_ilce = ic
                break

    # 4. Semt karışmasını önleme: Eğer semt seçildiyse ve adreste BAŞKA bir mahalle adı açıkça geçiyorsa ele!
    if norm_semt and norm_semt not in tam_metin and semt_listesi:
        for diger_sm in semt_listesi:
            d_sm_norm = ascii_normalize(diger_sm)
            if d_sm_norm != norm_semt and len(d_sm_norm) > 3:
                if re.search(rf"\b{re.escape(d_sm_norm)}\b", norm_adres):
                    return False, tespit_ilce

    return True, tespit_ilce

def web_sitesinden_email_bul(url):
    if not url:
        return "Bulunamadı"
    try:
        if not url.startswith("http"):
            url = "http://" + url
        resp = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=4)
        emails = set(re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", resp.text))
        gecerli = [e for e in emails if not e.endswith(('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'))]
        return ", ".join(list(gecerli)[:2]) if gecerli else "Bulunamadı"
    except Exception:
        return "Erişilemedi"

####### 4.asagıda ##########
def bolge_koordinat_getir(yer_adi):
    try:
        nom_url = "https://nominatim." + "openstreetmap.org/search"
        resp = requests.get(nom_url, params={"q": f"{yer_adi}, Türkiye", "format": "json", "limit": 1}, headers={"User-Agent": "FirmaCRM/1.0"}, timeout=6)
        if resp.status_code == 200 and resp.json():
            lat = resp.json()[0]["lat"]
            lon = resp.json()[0]["lon"]
            return f"@{lat},{lon},14z"
    except Exception:
        pass
    return ""

def tekil_harita_sorgusu(sorgu, sayfa=1, key_idx=0, gps_ll=""):
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    sonuclar = []

    for endpoint in ["places", "maps"]:
        url = "https://google." + f"serper.dev/{endpoint}"
        payload = {"q": sorgu, "gl": "tr", "hl": "tr"}
        if sayfa > 1:
            payload["page"] = sayfa
        if endpoint == "maps" and gps_ll:
            payload["ll"] = gps_ll
        for deneme in range(2):
            try:
                response = requests.post(url, headers=headers, json=payload, timeout=15)
                if response.status_code == 200:
                    data = response.json()
                    yerler = data.get("places", [])
                    sonuclar.extend(yerler)
                    break
                elif response.status_code in (429, 403):
                    secili_key = SERPER_KEYS[(key_idx + deneme + 1) % len(SERPER_KEYS)]
                    headers['X-API-KEY'] = secili_key
                    time.sleep(2.0)
                    st.session_state["son_api_durumu"] = f"Hata Kodu: {response.status_code} | Mesaj: {response.text[:160]}"

                else:
                    st.session_state["son_api_durumu"] = f"Hata Kodu: {response.status_code} | Mesaj: {response.text[:160]}"

            except Exception:
                time.sleep(0.5)
    return sonuclar

def google_bilgi_paneli_ara(ozel_kelime, il_adi, ilce_adi, semt_adi, key_idx=0):
    if not ozel_kelime:
        return []
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    
    hedef_konum = f"{semt_adi} {ilce_adi} {il_adi}".strip() if semt_adi else f"{ilce_adi} {il_adi}".strip()
    gps_ll = bolge_koordinat_getir(hedef_konum) or bolge_koordinat_getir(il_adi)

    bulunan_kartlar = []

    maps_url = "https://google." + "serper.dev/maps"
    sorgu_listesi = [
        ozel_kelime.strip(),
        f"{ozel_kelime.strip()} {il_adi}",
        f"{ozel_kelime.strip()} {ilce_adi} {il_adi}",
        f"{ozel_kelime.strip()} {semt_adi} {ilce_adi}",
        f"{ascii_normalize(ozel_kelime)} {ascii_normalize(il_adi)}"
    ]
    for q_map in list(dict.fromkeys([s.strip() for s in sorgu_listesi if s.strip()])):
        try:
            payload = {"q": q_map, "gl": "tr", "hl": "tr"}
            if gps_ll:
                payload["ll"] = gps_ll
            resp = requests.post(maps_url, headers=headers, json=payload, timeout=12)
            if resp.status_code == 200:
                for pl in resp.json().get("places", []):
                    pl["ozel_eslesme"] = True
                    bulunan_kartlar.append(pl)
        except Exception:
            pass

    search_url = "https://google." + "serper.dev/search"
    web_sorgulari = [
        ozel_kelime.strip(),
        f"{ozel_kelime.strip()} {il_adi}",
        f"{ozel_kelime.strip()} {ilce_adi} {il_adi}",
        f"{ozel_kelime.strip()} {semt_adi} {ilce_adi} {il_adi}"
    ]
    for q_web in list(dict.fromkeys([s.strip() for s in web_sorgulari if s.strip()])):
        try:
            resp = requests.post(search_url, headers=headers, json={"q": q_web, "gl": "tr", "hl": "tr", "location": f"{il_adi},Turkey"}, timeout=12)
            if resp.status_code == 200:
                data = resp.json()
                kg = data.get("knowledgeGraph")
                if kg and kg.get("title"):
                    bulunan_kartlar.append({
                        "cid": f"kg_{ascii_normalize(kg.get('title'))[:25]}",
                        "title": kg.get("title"),
                        "address": kg.get("address") or f"{semt_adi} {ilce_adi}/{il_adi}".strip(),
                        "phoneNumber": kg.get("phone") or "Yok",
                        "website": kg.get("website") or "",
                        "latitude": None,
                        "longitude": None,
                        "ozel_eslesme": True
                    })
                for pl in data.get("places", []):
                    pl["ozel_eslesme"] = True
                    bulunan_kartlar.append(pl)
                # Organik sonuçlarda işletme rehberi veya Yemeksepeti/Google Harita kaydı varsa onu da al
                for org in data.get("organic", []):
                    if ascii_normalize(ozel_kelime) in ascii_normalize(org.get("title", "") + " " + org.get("snippet", "")):
                        ozet = org.get("snippet", "")
                        tel_m = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                        bulunan_kartlar.append({
                            "cid": f"org_{ascii_normalize(org.get('title', ''))[:25]}",
                            "title": org.get("title", "").split("-")[0].split("|")[0].strip(),
                            "address": f"{semt_adi} {ilce_adi}/{il_adi} ({ozet[:70]}...)".strip(),
                            "phoneNumber": tel_m.group(1) if tel_m else "Yok",
                            "website": org.get("link", ""),
                            "latitude": None,
                            "longitude": None,
                            "ozel_eslesme": True
                        })
        except Exception:
            pass

    return bulunan_kartlar

#########  5. asagıda ######
def yandex_ve_ek_kaynak_ara(hedef_yer, sektor_sorgu, key_idx=0):
    url = "https://google." + "serper.dev/search"
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    
    ek_sorgular = [
        f'site:yandex.com.tr/harita "{hedef_yer}" {sektor_sorgu}',
        f'site:yandex.com.tr "{hedef_yer}" {sektor_sorgu} telefon adres',
        f'site:kompass.com "{hedef_yer}" {sektor_sorgu}',
        f'site:turkticaret.net "{hedef_yer}" {sektor_sorgu}',
        f'site:nerede360.com "{hedef_yer}" {sektor_sorgu}',
        f'site:firma-rehberi.net "{hedef_yer}" {sektor_sorgu}',
        f'"{hedef_yer}" {sektor_sorgu} telefon adres'
    ]
    bulunanlar = []
    for qs in ek_sorgular:
        for sayfa in range(1, 3):
            try:
                resp = requests.post(url, headers=headers, json={"q": qs.strip(), "gl": "tr", "hl": "tr", "num": 20, "page": sayfa}, timeout=12)
                if resp.status_code == 200:
                    organik = resp.json().get("organic", [])
                    if not organik:
                        break
                    for item in organik:
                        baslik = item.get("title", "").split("-")[0].split("|")[0].split("—")[0].strip()
                        ozet = item.get("snippet", "")
                        tel_eslesme = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                        tel = tel_eslesme.group(1) if tel_eslesme else "Yok"
                        kaynak_etiket = "[Yandex]" if "yandex" in item.get("link", "") else "[Web/Ticaret]"
                        if len(baslik) > 3 and ascii_normalize(hedef_yer.split()[0]) in ascii_normalize(baslik + " " + ozet):
                            bulunanlar.append({
                                "cid": f"ek_{ascii_normalize(baslik)[:28]}",
                                "title": f"{baslik} {kaynak_etiket}",
                                "address": f"{hedef_yer} ({ozet[:75]}...)",
                                "phoneNumber": tel,
                                "website": item.get("link", ""),
                                "latitude": None,
                                "longitude": None
                            })
                time.sleep(0.5)
            except Exception:
                pass
    return bulunanlar

def openstreetmap_firma_ara(il_adi, ilce_adi, semt_adi=""):
    try:
        aranacak = f"{semt_adi}, {ilce_adi}, {il_adi}, Türkiye" if semt_adi else f"{ilce_adi}, {il_adi}, Türkiye"
        nom_url = "https://nominatim." + "openstreetmap.org/search"
        nom_resp = requests.get(nom_url, params={"q": aranacak, "format": "json", "limit": 1}, headers={"User-Agent": "FirmaCRM/1.0"}, timeout=10)
        if nom_resp.status_code != 200 or not nom_resp.json():
            return []
        bbox = nom_resp.json()[0]["boundingbox"]
        s, n, w, e = bbox[0], bbox[1], bbox[2], bbox[3]

        overpass_url = "https://overpass-api." + "de/api/interpreter"
        query = f"""
        [out:json][timeout:30];
        (
          node["industrial"]({s},{w},{n},{e});
          way["industrial"]({s},{w},{n},{e});
          node["craft"]({s},{w},{n},{e});
          way["craft"]({s},{w},{n},{e});
          node["office"]({s},{w},{n},{e});
          way["office"]({s},{w},{n},{e});
          node["shop"]({s},{w},{n},{e});
          way["shop"]({s},{w},{n},{e});
          node["amenity"="restaurant"]({s},{w},{n},{e});
          node["amenity"="fast_food"]({s},{w},{n},{e});
          node["amenity"="cafe"]({s},{w},{n},{e});
          node["man_made"="works"]({s},{w},{n},{e});
          way["man_made"="works"]({s},{w},{n},{e});
        );
        out center;
        """
        ov_resp = requests.post(overpass_url, data={"data": query}, timeout=30)
        if ov_resp.status_code != 200:
            return []

        osm_sonuclar = []
        for el in ov_resp.json().get("elements", []):
            tags = el.get("tags", {})
            ad = tags.get("name")
            if not ad:
                continue
            lat = el.get("lat") or el.get("center", {}).get("lat")
            lon = el.get("lon") or el.get("center", {}).get("lon")
            sokak = tags.get("addr:street", "")
            no = tags.get("addr:housenumber", "")
            mah = tags.get("addr:suburb", semt_adi)
            tam_adres = f"{mah} {sokak} {no} {ilce_adi}/{il_adi}".strip()
            osm_sonuclar.append({
                "cid": f"osm_{el.get('id')}",
                "title": f"{ad} [OSM]",
                "address": tam_adres,
                "phoneNumber": tags.get("phone") or tags.get("contact:phone") or "Yok",
                "website": tags.get("website") or tags.get("contact:website") or "",
                "latitude": lat,
                "longitude": lon
            })
        return osm_sonuclar
    except Exception:
        return []

###########  6. asagıda ########
def web_rehber_firma_ara(hedef_yer, sektor_sorgu, key_idx=0):
    url = "https://google." + "serper.dev/search"
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    rehber_sorgular = [
        f'site:bulurum.com "{hedef_yer}" {sektor_sorgu}',
        f'site:yellowpages.com.tr "{hedef_yer}" {sektor_sorgu}',
        f'site:firmasec.com "{hedef_yer}" {sektor_sorgu}',
        f'site:findlocal.com.tr "{hedef_yer}" {sektor_sorgu}'
    ]
    bulunan_web_firmalar = []
    for qs in rehber_sorgular:
        for sayfa in range(1, 3):
            try:
                resp = requests.post(url, headers=headers, json={"q": qs.strip(), "gl": "tr", "hl": "tr", "num": 20, "page": sayfa}, timeout=10)
                if resp.status_code == 200:
                    organik = resp.json().get("organic", [])
                    if not organik:
                        break
                    for item in organik:
                        baslik = item.get("title", "").split("-")[0].split("|")[0].strip()
                        ozet = item.get("snippet", "")
                        tel_eslesme = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                        tel = tel_eslesme.group(1) if tel_eslesme else "Yok"
                        if len(baslik) > 3 and ascii_normalize(hedef_yer.split()[0]) in ascii_normalize(baslik + " " + ozet):
                            bulunan_web_firmalar.append({
                                "cid": f"web_{ascii_normalize(baslik)[:25]}",
                                "title": f"{baslik} [Rehber]",
                                "address": f"{hedef_yer} ({ozet[:70]}...)",
                                "phoneNumber": tel,
                                "website": item.get("link", ""),
                                "latitude": None,
                                "longitude": None
                            })
                time.sleep(0.5)
            except Exception:
                pass
    return bulunan_web_firmalar

def bolge_ic_noktalarini_getir(hedef_yer):
    try:
        prompt = f"Türkiye '{hedef_yer}' içindeki tüm sanayi sitelerini, iş merkezlerini, caddeleri, bulvarları ve ara sokakları (en fazla 40 adet) sadece virgülle ayırarak yaz. Başka kelime yazma."
        res = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
        return [x.strip() for x in res.text.split(",") if x.strip()][:40]
    except Exception:
        return []

############  7. asagıda ########
def derin_firma_ara(hedef_yer, sektor_sorgu, arama_modu="Süper Derin", alt_semtler=None, ilerleme_cubugu=None, il_adi="", ilce_adi="", semt_adi="", ozel_kelime=""):
    sorgular = []
    dev_sektor_havuzu = [
        "sanayi ticaret ltd şti", "a.ş.", "fabrika", "üretim imalat", "atölye",
        "makine", "metal", "çelik", "plastik", "kalıp", "tekstil", "konfeksiyon",
        "otomotiv", "yedek parça", "lojistik", "nakliye", "gıda", "ambalaj",
        "matbaa", "kimya", "boya", "inşaat", "yapı malzemeleri", "elektrik",
        "elektronik", "otomasyon", "yazılım", "mobilya", "ahşap", "cam",
        "mermer", "medikal", "kozmetik", "soğutma", "havalandırma", "vinç",
        "hırdavat", "demir", "alüminyum", "döküm", "kaynak", "cnc torna",
        "lazer kesim", "paketleme", "depolama", "mühendislik", "kauçuk",
        "restoran", "lokanta", "kafe", "market", "fırın", "pastane", "kasap",
        "döner", "kebap", "tantuni", "yemek", "catering", "esnaf", "ticaret", "mağaza"
    ]
    alfabe_ve_rakamlar = list("ABCDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ0123456789")

    tum_yerler = []
    gorulen_idler = set()
    gps_ll = bolge_koordinat_getir(hedef_yer) or bolge_koordinat_getir(il_adi)

    if ozel_kelime:
        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.05, text=f"'{ozel_kelime}' için GPS Mobil Harita & Bilgi Paneli kontrol ediliyor...")
        for yer in google_bilgi_paneli_ara(ozel_kelime, il_adi, ilce_adi, semt_adi, 0):
            p_id = str(yer.get("cid") or yer.get("title") + yer.get("address", ""))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        sorgular.extend([
            f"{ozel_kelime}",
            f"{ozel_kelime} {il_adi}",
            f"{ozel_kelime} {ilce_adi} {il_adi}",
            f"{ozel_kelime} {hedef_yer}",
            f"{ascii_normalize(ozel_kelime)} {ascii_normalize(hedef_yer)}"
        ])

    if "Hızlı" in arama_modu:
        if sektor_sorgu:
            sorgular.extend([f"{hedef_yer} {sektor_sorgu}", f"{hedef_yer} {sektor_sorgu} firmaları"])
        else:
            sorgular.extend([f"{hedef_yer} firmalar", f"{hedef_yer} işletmeler", f"{hedef_yer} sanayi"])
        max_sayfa = 2
        bot_sayisi = 3
        gecikme = 0.2
    elif "Yavaş" in arama_modu:
        if sektor_sorgu:
            sorgular.extend([f"{hedef_yer} {sektor_sorgu}", f"{hedef_yer} {sektor_sorgu} firmaları", f"{hedef_yer} {sektor_sorgu} işletmeleri"])
        else:
            for anahtar in dev_sektor_havuzu[:20]:
                sorgular.append(f"{hedef_yer} {anahtar}")
        max_sayfa = 3
        bot_sayisi = 3
        gecikme = 0.4
    else:
        ic_caddeler = bolge_ic_noktalarini_getir(hedef_yer)
        if sektor_sorgu:
            sorgular.extend([
                f"{hedef_yer} {sektor_sorgu}",
                f"{hedef_yer} {sektor_sorgu} firmaları",
                f"{hedef_yer} {sektor_sorgu} işletmeleri",
                f"{hedef_yer} {sektor_sorgu} dükkan mağaza",
                f"{hedef_yer} {sektor_sorgu} üretim imalat"
            ])
            for cad in ic_caddeler:
                sorgular.append(f"{cad} {hedef_yer} {sektor_sorgu}")
            for h in alfabe_ve_rakamlar:
                sorgular.append(f"{hedef_yer} {sektor_sorgu} {h}")
            if alt_semtler:
                for sm in alt_semtler[:40]:
                    sorgular.append(f"{sm} {hedef_yer} {sektor_sorgu}")
        else:
            for anahtar in dev_sektor_havuzu:
                sorgular.append(f"{hedef_yer} {anahtar}")
            for cad in ic_caddeler:
                sorgular.append(f"{cad} {hedef_yer} işletme")
                sorgular.append(f"{cad} {hedef_yer} ticaret")
            for h in alfabe_ve_rakamlar:
                sorgular.append(f"{hedef_yer} {h}")
            if alt_semtler:
                for sm in alt_semtler[:40]:
                    sorgular.append(f"{sm} {hedef_yer} işletme")
                    sorgular.append(f"{sm} {hedef_yer} ticaret")
        max_sayfa = 3
        bot_sayisi = 2
        gecikme = 0.5

    benzersiz_sorgular = list(dict.fromkeys([s.strip() for s in sorgular if s.strip()]))
    gorevler = [(s, p, idx) for idx, s in enumerate(benzersiz_sorgular) for p in range(1, max_sayfa + 1)]
    toplam_gorev = len(gorevler) + 3
    tamamlanan = 0

    yasakli_kelimeler = ["bölge müdürlüğü", "osb müdürlüğü", "yönetim kurulu", "sanayi sitesi yönetimi", "sosyal tesis"]

    def calistir_ve_bekle(s, p, k_idx):
        res = tekil_harita_sorgusu(s, p, k_idx, gps_ll=gps_ll)
        if gecikme > 0:
            time.sleep(gecikme)
        return res

    with ThreadPoolExecutor(max_workers=bot_sayisi) as executor:
        gelecek_sonuclar = {executor.submit(calistir_ve_bekle, s, p, k_idx): (s, p) for s, p, k_idx in gorevler}
        for future in as_completed(gelecek_sonuclar):
            tamamlanan += 1
            if ilerleme_cubugu is not None:
                ilerleme_cubugu.progress(min(tamamlanan / toplam_gorev, 0.90), text=f"1/4 Google Haritalar (Esnek & Mobil): {tamamlanan}/{len(gorevler)} sorgu | Ham kayıt: {len(tum_yerler)}")

            sonuclar = future.result()
            for yer in sonuclar:
                baslik_kucuk = ascii_normalize(yer.get("title", ""))
                if any(k in baslik_kucuk for k in yasakli_kelimeler):
                    continue
                if baslik_kucuk.endswith("osb") or baslik_kucuk.endswith("organize sanayi bolgesi"):
                    continue

                p_id = str(yer.get("cid") or yer.get("title") + yer.get("address", ""))
                if p_id not in gorulen_idler:
                    gorulen_idler.add(p_id)
                    tum_yerler.append(yer)

    if "Süper Derin" in arama_modu:
        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.92, text="2/4 OpenStreetMap (Açık Harita Veritabanı) taranıyor...")
        for yer in openstreetmap_firma_ara(il_adi, ilce_adi, semt_adi):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.95, text="3/4 Yandex Haritalar ve Ticaret Sicil/Oda kayıtları taranıyor...")
        for yer in yandex_ve_ek_kaynak_ara(hedef_yer, sektor_sorgu, 0):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.98, text="4/4 Türk Firma Rehberleri (Bulurum, YellowPages, Firmasec) taranıyor...")
        for yer in web_rehber_firma_ara(hedef_yer, sektor_sorgu, 0):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

    return tum_yerler

######  8. asagıda ########
# ==========================================
# 3. VERİLERİ ÇEKME VE SOL MENÜ KLASÖR AĞACI
# ==========================================
tum_kayitlar_res = supabase.table("firmalar").select("*").order("olusturulma_tarihi", desc=True).execute()
tum_kayitlar = tum_kayitlar_res.data

kayitli_liste = [k for k in tum_kayitlar if k["durum"] == "Kaydedildi"]
gorusulen_liste = [k for k in tum_kayitlar if k["durum"] == "Görüşüldü"]

for k_adi, v_deg in [("aktif_ekran", "arama"), ("secili_il", "Tümü"), ("secili_ilce", "Tümü"), ("secili_alt_klasor", "Tümü")]:
    if k_adi not in st.session_state:
        st.session_state[k_adi] = v_deg

st.sidebar.title("🧭 CRM Klasörleri")
if st.sidebar.button("🔍 Akıllı Firma Arama", use_container_width=True, type="primary" if st.session_state["aktif_ekran"] == "arama" else "secondary"):
    st.session_state["aktif_ekran"] = "arama"
    st.rerun()

def yan_menu_agaci(liste, durum_kodu, baslik_ikon, baslik_adi):
    st.sidebar.divider()
    if st.sidebar.button(f"{baslik_ikon} {baslik_adi} ({len(liste)})", use_container_width=True):
        st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": "Tümü", "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
        st.rerun()
    for il in sorted(list(set(k.get("il") or "Diğer" for k in liste))):
        il_f = [k for k in liste if (k.get("il") or "Diğer") == il]
        acik = (st.session_state["aktif_ekran"] == durum_kodu and st.session_state["secili_il"] == il)
        with st.sidebar.expander(f"🏙️ {il} ({len(il_f)})", expanded=acik):
            if st.button(f"📂 Tüm {il} ({len(il_f)})", key=f"{durum_kodu}_il_{il}", use_container_width=True):
                st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
                st.rerun()
            for ilce in sorted(list(set(k.get("ilce") or "Merkez" for k in il_f))):
                ilce_f = [k for k in il_f if (k.get("ilce") or "Merkez") == ilce]
                if st.button(f"📍 {ilce} ({len(ilce_f)})", key=f"{durum_kodu}_ic_{il}_{ilce}", use_container_width=True):
                    st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": ilce, "secili_alt_klasor": "Tümü"})
                    st.rerun()
                alt_klasorler = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in ilce_f)))
                if len(alt_klasorler) > 1 or (len(alt_klasorler) == 1 and alt_klasorler[0] != "Genel"):
                    for ak in alt_klasorler:
                        ak_cnt = len([k for k in ilce_f if (k.get("alt_klasor") or "Genel").strip() == ak])
                        if st.button(f"   └ 🏷️ {ak} ({ak_cnt})", key=f"{durum_kodu}_ak_{il}_{ilce}_{ak}", use_container_width=True):
                            st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": ilce, "secili_alt_klasor": ak})
                            st.rerun()

yan_menu_agaci(kayitli_liste, "Kaydedildi", "📁", "Kayıtlı Firmalar")
yan_menu_agaci(gorusulen_liste, "Görüşüldü", "🤝", "Görüşülen Firmalar")

########### 9. asagıda #######
# ==========================================
# 4. SAĞ EKRAN: AKILLI ARAMA SAYFASI
# ==========================================
if st.session_state["aktif_ekran"] == "arama":
    st.title("🔍 Akıllı İl / İlçe / Semt ve Sektör Bazlı Firma Keşfi")
    
    c1, c2, c3, c4 = st.columns([2, 2, 2, 2])
    with c1:
        tum_iller_listesi = ["Şehir Seçin..."] + sorted(list(TR_SEHIRLER.keys()))
        secilen_il_kutu = st.selectbox("1. Şehir (81 İl):", tum_iller_listesi)
        girilen_il = "" if secilen_il_kutu == "Şehir Seçin..." else secilen_il_kutu
    with c2:
        ilce_secenekleri = ["Tüm İlçeler (Otomatik Ayır)"] + (TR_SEHIRLER.get(girilen_il, []) if girilen_il else [])
        secilen_ilce = st.selectbox("2. İlçe Seçin:", ilce_secenekleri)
    with c3:
        semt_listesi = ilce_semtlerini_getir(girilen_il, secilen_ilce) if (girilen_il and not secilen_ilce.startswith("Tüm İlçeler")) else []
        semt_etiketi = f"3. Semt / Mahalle ({len(semt_listesi)} Mahalle):" if semt_listesi else "3. Semt / Mahalle:"
        semt_secenekleri = ["Tüm Semtler"] + semt_listesi
        secilen_semt = st.selectbox(semt_etiketi, semt_secenekleri)
    with c4:
        hazir_sektorler = ["Tümü (Genel)", "Tekstil", "Plastik", "Makine", "Metal & Çelik", "Lojistik", "Otomotiv", "Gıda", "Kimya", "İnşaat", "Yazılım", "Diğer (Manuel Yaz)"]
        secilen_sektor = st.selectbox("4. Sektör Seçin:", hazir_sektorler)
        if secilen_sektor == "Diğer (Manuel Yaz)":
            secilen_sektor = st.text_input("Sektör Adını Yazın:", placeholder="Örn: Ambalaj, Mobilya")

    ozel_anahtar_kelime = st.text_input(
        "🎯 Özel Arama Anahtar Kelimesi veya İşletme Adı (İsteğe Bağlı):",
        placeholder="Örn: tantuni gör, döner, kalıp veya doğrudan işletme adı..."
    )

    if not girilen_il:
        hedef_bolge = ""
    elif secilen_ilce.startswith("Tüm İlçeler"):
        hedef_bolge = girilen_il
    elif secilen_semt != "Tüm Semtler":
        hedef_bolge = f"{secilen_semt} {secilen_ilce} {girilen_il}"
    else:
        hedef_bolge = f"{secilen_ilce} {girilen_il}"

    col_opt1, col_opt2, col_opt3 = st.columns([2.5, 1.5, 1.5])
    with col_opt1:
        arama_modu = st.radio(
            "⚙️ Arama Modu Seçin:",
            ["⚡ Hızlı Arama", "🐢 Yavaş Arama (Dengeli)", "🚀 Süper Derin (A-Z & 0-9 + OSM + Yandex + Rehberler)"],
            index=2,
            horizontal=True
        )
    with col_opt2:
        st.write("")
        semt_adres_sarti = st.checkbox("📍 Adreste Mahalle Adı Yazsın", value=False)
    with col_opt3:
        st.write("")
        email_tara = st.checkbox("✉️ Web Sitelerinden E-posta Tara", value=False)

    if girilen_il:
        if st.button("🤖 Bölgedeki OSB ve Sanayi Sitelerini Öner"):
            with st.spinner("Sanayi bölgeleri taranıyor..."):
                try:
                    prompt = f"Türkiye '{hedef_bolge}' bölgesindeki OSB, sanayi siteleri ve '{hedef_bolge} OSB Dışı' seçeneğini sadece virgülle ayırarak yaz."
                    res = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
                    st.session_state["sanayi_onerileri"] = [x.strip() for x in res.text.split(",") if x.strip()]
                except Exception:
                    st.session_state["sanayi_onerileri"] = [f"{hedef_bolge} OSB", f"{hedef_bolge} OSB Dışı"]

    oneriler = st.session_state.get("sanayi_onerileri", [])
    secilen_sanayi = st.radio("5. Sanayi Bölgesi / Alt Filtre Seçin:", ["Tümü"] + oneriler, horizontal=True) if oneriler else ""

    ara_tiklandi = st.button("🔍 Firmaları Ara", type="primary")
    sonuc_konteyneri = st.empty()

    if ara_tiklandi:
        if not girilen_il:
            sonuc_konteyneri.warning("Lütfen listeden bir Şehir (İl) seçin.")
        else:
            st.session_state["arama_sonuclari"] = []
            st.session_state["arama_yapildi_mi"] = True
            sonuc_konteyneri.empty()

            temel_sektor = "" if secilen_sektor == "Tümü (Genel)" else secilen_sektor
            ek_kelime = ozel_anahtar_kelime.strip()
            sektor_sorgu = f"{temel_sektor} {ek_kelime}".strip()

            sanayi_sorgu = "" if secilen_sanayi in ("", "Tümü") else secilen_sanayi
            aranacak_yer = sanayi_sorgu if sanayi_sorgu else hedef_bolge
            alt_semtler_havuzu = semt_listesi if (secilen_semt == "Tüm Semtler" and not sanayi_sorgu) else []
            
            ilerleme = st.progress(0.0, text=f"'{aranacak_yer}' ({sektor_sorgu or 'Tüm Sektörler'}) için tarama başlatıldı...")
            bulunanlar = derin_firma_ara(
                aranacak_yer, 
                sektor_sorgu, 
                arama_modu=arama_modu, 
                alt_semtler=alt_semtler_havuzu, 
                ilerleme_cubugu=ilerleme,
                il_adi=girilen_il,
                ilce_adi="" if secilen_ilce.startswith("Tüm İlçeler") else secilen_ilce,
                semt_adi="" if secilen_semt == "Tüm Semtler" else secilen_semt,
                ozel_kelime=ek_kelime
            )
            ilerleme.empty()

            kayitli_idler = {item["place_id"] for item in supabase.table("firmalar").select("place_id").execute().data}
            islenmis_liste = []
            gorulen_telefonlar = set()
            gorulen_cekirdek_isimler = set()

            bulunanlar.sort(key=lambda x: (
                0 if not x.get("title", "").endswith("]") else 1,
                0 if x.get("phoneNumber") and x.get("phoneNumber") != "Yok" else 1,
                len(x.get("title", ""))
            ))

            for yer in bulunanlar:
                adres = yer.get("address", "Yok")
                firma_adi = yer.get("title", "")
                norm_adr = ascii_normalize(adres)
                ozel_eslesme_mi = yer.get("ozel_eslesme", False)
                
                gecerli_mi, tespit_ilce = esnek_bolge_dogrula(
                    adres, firma_adi, girilen_il, secilen_ilce, secilen_semt, semt_listesi, ozel_eslesme=ozel_eslesme_mi
                )
                if not gecerli_mi:
                    continue

                if semt_adres_sarti and secilen_semt != "Tüm Semtler":
                    if ascii_normalize(secilen_semt) not in norm_adr:
                        continue

                tel_ham = yer.get("phoneNumber", "Yok")
                tel_rakamlar = re.sub(r"\D", "", str(tel_ham))[-10:]
                
                temiz_ad = re.sub(r"\(.*?\)|\[.*?\]|@.*", "", firma_adi).split(",")[0].split("-")[0]
                cekirdek_ad = ascii_normalize(temiz_ad)[:22]

                if len(tel_rakamlar) == 10 and tel_rakamlar in gorulen_telefonlar:
                    continue
                if len(cekirdek_ad) >= 5 and f"{cekirdek_ad}_{ascii_normalize(tespit_ilce)}" in gorulen_cekirdek_isimler:
                    continue

                if len(tel_rakamlar) == 10:
                    gorulen_telefonlar.add(tel_rakamlar)
                if len(cekirdek_ad) >= 5:
                    gorulen_cekirdek_isimler.add(f"{cekirdek_ad}_{ascii_normalize(tespit_ilce)}")

                p_id = str(yer.get("cid") or firma_adi + adres)
                zaten_kayitli = p_id in kayitli_idler
                durum_etiketi = "🔴 KAYITLI" if zaten_kayitli else "🟢 YENİ"
                web = yer.get("website", "")
                email = (web_sitesinden_email_bul(web) if email_tara else "Taranmadı") if web else "Web Sitesi Yok"
                
                osb_mi = ("osb" in aranacak_yer.lower() and "dışı" not in aranacak_yer.lower()) or ("osb" in norm_adr) or ("organize sanayi" in norm_adr)
                if osb_mi and "(OSB)" not in firma_adi:
                    firma_adi = f"{firma_adi} (OSB)"
                
                islenmis_liste.append({
                    "Kaydet": not zaten_kayitli,
                    "Durum": durum_etiketi,
                    "place_id": p_id,
                    "Firma Adı": firma_adi,
                    "İl": girilen_il,
                    "İlçe": tespit_ilce,
                    "Telefon": tel_ham,
                    "Email": email,
                    "Adres": adres,
                    "Web Sitesi": web,
                    "enlem": yer.get("latitude"),
                    "boylam": yer.get("longitude")
                })
            st.session_state["arama_sonuclari"] = islenmis_liste
            st.session_state["son_secilen_semt"] = secilen_semt if secilen_semt != "Tüm Semtler" else ""

########### 10. asagıda #######
    with sonuc_konteyneri.container():
        if st.session_state.get("arama_yapildi_mi") and not st.session_state.get("arama_sonuclari"):
            st.error("❌ **0 Sonuç Bulundu:** Seçtiğiniz kriterlere uygun bir işletme tespit edilemedi. Özel anahtar kelimeyi kısaltarak veya semti 'Tüm Semtler' seçerek tekrar deneyebilirsiniz.")
            api_notu = st.session_state.get("son_api_durumu", "")
            if api_notu and api_notu != "OK":
                st.warning(f"⚠️ **API Teşhis Raporu:** {api_notu}")

        elif st.session_state.get("arama_sonuclari"):
            tum_sonuclar = st.session_state["arama_sonuclari"]
            
            arama_ici_filtre = st.text_input(
                "🔎 Bulunan Sonuçlar İçinde Kelime Ara (Kayıt Öncesi Süzme):",
                placeholder="Örn: inşaat, elif, tantuni, makine... (Firma adı veya adres içinde anlık süzer)",
                key="bulunan_sonuc_filtre"
            )
            
            if arama_ici_filtre.strip():
                aranan_norm = ascii_normalize(arama_ici_filtre)
                filtreli_indeksler = [
                    i for i, x in enumerate(tum_sonuclar)
                    if aranan_norm in ascii_normalize(f"{x['Firma Adı']} {x['Adres']} {x['Telefon']}")
                ]
                gosterilen_sonuclar = [tum_sonuclar[i] for i in filtreli_indeksler]
            else:
                filtreli_indeksler = list(range(len(tum_sonuclar)))
                gosterilen_sonuclar = tum_sonuclar

            yeni_sayisi = len([x for x in gosterilen_sonuclar if "YENİ" in x["Durum"]])
            st.info(f"Listelenen: **{len(gosterilen_sonuclar)}** / Toplam Bulunan: **{len(tum_sonuclar)}** işletme (**{yeni_sayisi}** tanesi yeni).")
            
            if gosterilen_sonuclar:
                df = pd.DataFrame(gosterilen_sonuclar)
                duzenlenen_df = st.data_editor(
                    df.drop(columns=["place_id", "enlem", "boylam"]),
                    column_config={
                        "Kaydet": st.column_config.CheckboxColumn("Kaydet", default=True),
                        "Durum": st.column_config.TextColumn("Durum", disabled=True),
                        "Firma Adı": st.column_config.TextColumn("Firma Adı"),
                        "İl": st.column_config.TextColumn("İl"),
                        "İlçe": st.column_config.TextColumn("İlçe"),
                        "Telefon": st.column_config.TextColumn("Telefon"),
                        "Email": st.column_config.TextColumn("Email"),
                        "Adres": st.column_config.TextColumn("Adres"),
                        "Web Sitesi": st.column_config.TextColumn("Web Sitesi")
                    },
                    use_container_width=True,
                    hide_index=True
                )
                
                mevcut_klasorler = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in tum_kayitlar)))
                varsayilan_semt_klasor = st.session_state.get("son_secilen_semt", "")
                
                k_col1, k_col2 = st.columns([2, 2])
                with k_col1:
                    secilen_mevcut_ak = st.selectbox("Kayıt Edilecek Özel Klasör Seçin:", ["Yeni Klasör Adı Yaz..."] + mevcut_klasorler, key="arama_ak_sec")
                with k_col2:
                    if secilen_mevcut_ak == "Yeni Klasör Adı Yaz...":
                        hedef_alt_klasor = st.text_input("Özel Klasör Adı Girin (Semt seçiliyse otomatik gelir):", value=varsayilan_semt_klasor, placeholder="Örn: Kiçiköy, Tantuniciler, Tekstil", key="arama_ak_yeni")
                    else:
                        hedef_alt_klasor = secilen_mevcut_ak

                if st.button("💾 Ekranda Seçili Olan Yeni Firmaları Klasöre Kaydet", type="primary"):
                    kayit_klasor_adi = hedef_alt_klasor.strip() if hedef_alt_klasor.strip() else "Genel"
                    toplu_veriler = []
                    secili_orijinal_indeksler = []

                    for tablo_idx, row in duzenlenen_df.iterrows():
                        orijinal_idx = filtreli_indeksler[tablo_idx]
                        orijinal = tum_sonuclar[orijinal_idx]
                        if row["Kaydet"] and "YENİ" in orijinal["Durum"]:
                            toplu_veriler.append({
                                "place_id": orijinal.get("place_id"),
                                "firma_adi": row["Firma Adı"],
                                "kategori_basligi": row["İl"],
                                "bolge": row["İlçe"],
                                "il": row["İl"],
                                "ilce": row["İlçe"],
                                "alt_klasor": kayit_klasor_adi,
                                "telefon": row["Telefon"],
                                "email": row["Email"],
                                "adres": row["Adres"],
                                "web_sitesi": row["Web Sitesi"],
                                "enlem": orijinal.get("enlem"),
                                "boylam": orijinal.get("boylam"),
                                "durum": "Kaydedildi",
                                "notlar": ""
                            })
                            secili_orijinal_indeksler.append(orijinal_idx)

                    if not toplu_veriler:
                        st.warning("Kaydedilecek yeni seçili firma bulunamadı.")
                    else:
                        try:
                            with st.spinner(f"{len(toplu_veriler)} adet firma toplu olarak kaydediliyor, lütfen bekleyin..."):
                                supabase.table("firmalar").upsert(toplu_veriler, on_conflict="place_id", ignore_duplicates=True).execute()
                            for o_idx in secili_orijinal_indeksler:
                                st.session_state["arama_sonuclari"][o_idx]["Durum"] = "🔴 KAYITLI"
                                st.session_state["arama_sonuclari"][o_idx]["Kaydet"] = False
                            st.success(f"{len(toplu_veriler)} adet firma '{kayit_klasor_adi}' klasörüne güvenle kaydedildi!")
                            time.sleep(1)
                            st.rerun()
                        except Exception:
                            st.error("Kayıt sırasında geçici bir bağlantı hatası oluştu, sonuçlarınız korundu. Tekrar deneyebilirsiniz.")
            else:
                st.warning("Yazdığınız kelimeyle eşleşen bir sonuç bulunamadı.")

########## # 11. asagıda ######
    st.divider()

    # ==========================================
    # MANUEL FİRMA EKLEME FORMU
    # ==========================================
    with st.expander("➕ Manuel Firma Ekle (Listede Olmayan Firmayı Kendiniz Kaydedin)", expanded=False):
        m_col1, m_col2, m_col3 = st.columns(3)
        m_il = m_col1.selectbox("Şehir (İl)*:", sorted(list(TR_SEHIRLER.keys())), key="man_il")
        m_ilce = m_col2.selectbox("İlçe*:", TR_SEHIRLER.get(m_il, ["Merkez"]), key="man_ilce")
        m_osb = m_col3.checkbox("🏭 Bu firma OSB içinde yer alıyor", value=False, key="man_osb")

        m_ak = st.text_input("Özel Klasör / Semt Adı (İsteğe Bağlı):", placeholder="Örn: Kiçiköy, Tekstil, VIP Müşteriler (Boş kalırsa 'Genel' olur)", key="man_ak")

        m_c1, m_c2 = st.columns(2)
        m_ad = m_c1.text_input("Firma Adı*:", placeholder="Örn: Tantuni Gör", key="man_ad")
        m_tel = m_c2.text_input("Telefon:", placeholder="Örn: (0352) 383 00 38", key="man_tel")

        m_c3, m_c4 = st.columns(2)
        m_email = m_c3.text_input("E-posta:", placeholder="Örn: info@firma.com", key="man_email")
        m_web = m_c4.text_input("Web Sitesi:", placeholder="Örn: https://firma.com", key="man_web")

        m_adres = st.text_input("Açık Adres (Yakınlık hesaplaması için önerilir):", placeholder="Örn: Kiçiköy, Atatürk Blv. No:109, 38280 Talas/Kayseri", key="man_adres")
        m_not = st.text_input("Başlangıç Notu (İsteğe Bağlı):", placeholder="Örn: Fuar standında görüşüldü, katalog istendi.", key="man_not")

        if st.button("💾 Manuel Firmayı Kaydet", type="primary", key="btn_man_kaydet"):
            if not m_ad.strip():
                st.warning("Lütfen en azından Firma Adını girin.")
            else:
                kayit_adi = m_ad.strip()
                if m_osb and "(OSB)" not in kayit_adi:
                    kayit_adi = f"{kayit_adi} (OSB)"
                
                lat, lon = None, None
                if m_adres.strip():
                    harita_bul = tekil_harita_sorgusu(f"{kayit_adi} {m_adres.strip()}")
                    if harita_bul and harita_bul[0].get("latitude"):
                        lat = harita_bul[0].get("latitude")
                        lon = harita_bul[0].get("longitude")

                manuel_id = f"manuel_{ascii_normalize(kayit_adi)}_{ascii_normalize(m_ilce)}"
                man_klasor = m_ak.strip() if m_ak.strip() else "Genel"
                veri = {
                    "place_id": manuel_id,
                    "firma_adi": kayit_adi,
                    "kategori_basligi": m_il,
                    "bolge": m_ilce,
                    "il": m_il,
                    "ilce": m_ilce,
                    "alt_klasor": man_klasor,
                    "telefon": m_tel.strip() or "Yok",
                    "email": m_email.strip() or "Yok",
                    "adres": m_adres.strip() or f"{m_ilce} / {m_il}",
                    "web_sitesi": m_web.strip(),
                    "enlem": lat,
                    "boylam": lon,
                    "durum": "Kaydedildi",
                    "notlar": m_not.strip()
                }
                try:
                    supabase.table("firmalar").upsert([veri], on_conflict="place_id", ignore_duplicates=True).execute()
                    st.success(f"'{kayit_adi}' başarıyla {m_il} > {m_ilce} > {man_klasor} klasörüne eklendi!")
                    time.sleep(1)
                    st.rerun()
                except Exception:
                    st.error("Kayıt sırasında bir hata oluştu.")

########### 12  parca ##
# ==========================================
# 5. SAĞ EKRAN: KLASÖR İÇERİĞİ, KELİME ARAMA, TAŞIMA VE SİLME
# ==========================================
else:
    @st.dialog("⚠️ Silme Onayı")
    def silme_onay_penceresi(silinecek_idler, aciklama):
        st.warning(f"**{aciklama}** kalıcı olarak silinecektir.")
        st.write("Bu işlem geri alınamaz. Devam etmek istiyor musunuz?")
        col_onay1, col_onay2 = st.columns(2)
        if col_onay1.button("✅ Evet, Kalıcı Olarak Sil", type="primary", use_container_width=True):
            for s_id in silinecek_idler:
                supabase.table("firmalar").delete().eq("id", s_id).execute()
            st.success("Kayıtlar başarıyla silindi!")
            st.rerun()
        if col_onay2.button("❌ Vazgeç", use_container_width=True):
            st.rerun()

    aktif_durum = st.session_state["aktif_ekran"]
    sec_il = st.session_state["secili_il"]
    sec_ilce = st.session_state["secili_ilce"]
    sec_ak = st.session_state.get("secili_alt_klasor", "Tümü")
    
    baslik_ikon = "📁 Kayıtlı Firmalar" if aktif_durum == "Kaydedildi" else "🤝 Görüşülen Firmalar"
    konum_yolu = "Tüm Şehirler" if sec_il == "Tümü" else (f"{sec_il} > Tüm İlçeler" if sec_ilce == "Tümü" else (f"{sec_il} > {sec_ilce}" if sec_ak == "Tümü" else f"{sec_il} > {sec_ilce} > 🏷️ {sec_ak}"))
    
    havuz = kayitli_liste if aktif_durum == "Kaydedildi" else gorusulen_liste
    bolge_filtrelenmis = [
        k for k in havuz 
        if (sec_il == "Tümü" or (k.get("il") or "Diğer") == sec_il)
        and (sec_ilce == "Tümü" or (k.get("ilce") or "Merkez") == sec_ilce)
        and (sec_ak == "Tümü" or (k.get("alt_klasor") or "Genel").strip() == sec_ak)
    ]

    klasor_ici_arama = st.text_input(
        f"🔍 '{konum_yolu}' İçinde Firma / Kelime Ara (Sektör ve Klasör Fark Etmeksizin):",
        placeholder="Örn: elif, inşaat, makine, 0216... (Firma adı, adres, telefon veya notlarda arar)",
        key="kayitli_kelime_arama"
    )

    if klasor_ici_arama.strip():
        aranan_k = ascii_normalize(klasor_ici_arama)
        filtrelenmis = [
            k for k in bolge_filtrelenmis
            if aranan_k in ascii_normalize(f"{k.get('firma_adi', '')} {k.get('adres', '')} {k.get('telefon', '')} {k.get('notlar', '')} {k.get('alt_klasor', '')}")
        ]
    else:
        filtrelenmis = bolge_filtrelenmis
    
    st.title(f"{baslik_ikon} | {konum_yolu} ({len(filtrelenmis)} Firma)")

########## 13. asagıda ######
    if not filtrelenmis:
        st.info("Bu aramaya veya klasöre uygun firma bulunamadı.")
    else:
        benzer_goster = st.checkbox("👯 Sadece Benzer / Mükerrer Kayıtları Göster", value=False)
        if benzer_goster:
            benzer_liste = []
            for i in range(len(filtrelenmis)):
                f1 = filtrelenmis[i]
                ad1 = ascii_normalize(re.sub(r"\(.*?\)|\[.*?\]", "", f1.get("firma_adi", "")))[:16]
                tel1 = re.sub(r"\D", "", str(f1.get("telefon", "")))[-10:]
                eslesme_var = False
                for j in range(len(filtrelenmis)):
                    if i == j:
                        continue
                    f2 = filtrelenmis[j]
                    ad2 = ascii_normalize(re.sub(r"\(.*?\)|\[.*?\]", "", f2.get("firma_adi", "")))[:16]
                    tel2 = re.sub(r"\D", "", str(f2.get("telefon", "")))[-10:]
                    if (len(tel1) == 10 and tel1 == tel2) or (len(ad1) >= 5 and ad1 == ad2):
                        eslesme_var = True
                        break
                if eslesme_var:
                    benzer_liste.append(f1)
            filtrelenmis = sorted(benzer_liste, key=lambda x: ascii_normalize(x.get("firma_adi", "")))
            st.warning(f"👯 Benzer veya aynı olan **{len(filtrelenmis)}** kayıt süzüldü.")

        tab_liste, tab_tasi, tab_sil, tab_rota = st.tabs([
            f"📋 Firma Listesi ({len(filtrelenmis)})",
            "📂 Özel Klasöre Taşı",
            "🗑️ Toplu Silme Modu",
            "🗺️ Akıllı Rota Haritası"
        ])

        # --- SEKME 2: ÖZEL KLASÖRE TAŞIMA ---
        with tab_tasi:
            st.info("Özel bir alt klasöre taşımak istediğiniz firmaları işaretleyin:")
            tasi_col1, tasi_col2 = st.columns([2, 2])
            mevcut_ak_list = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in tum_kayitlar)))
            sec_ak_hedef = tasi_col1.selectbox("Hedef Klasör Seç:", ["Yeni Klasör Oluştur..."] + mevcut_ak_list, key="tasi_ak_sec")
            if sec_ak_hedef == "Yeni Klasör Oluştur...":
                yeni_ak_isim = tasi_col2.text_input("Yeni Klasör Adı Yazın:", placeholder="Örn: Kiçiköy, Tekstil Firmaları", key="tasi_ak_yeni")
            else:
                yeni_ak_isim = sec_ak_hedef

            def tasi_hepsini_degistir():
                durum = st.session_state["tasi_tumunu_sec"]
                for item in filtrelenmis:
                    st.session_state[f"tasi_chk_{item['id']}"] = durum

            st.checkbox(f"☑️ Tümünü Seç ({len(filtrelenmis)} Firma)", key="tasi_tumunu_sec", on_change=tasi_hepsini_degistir)
            tasinacak_idler = []
            for f in filtrelenmis:
                mevcut_etiket = f.get("alt_klasor") or "Genel"
                if st.checkbox(f"{f['firma_adi']} [Mevcut: {mevcut_etiket}]", key=f"tasi_chk_{f['id']}"):
                    tasinacak_idler.append(f["id"])

            if tasinacak_idler:
                if not yeni_ak_isim.strip():
                    st.warning("Lütfen sağ kutuya hedef klasör adını yazın.")
                elif st.button(f"📂 Seçili {len(tasinacak_idler)} Firmayı '{yeni_ak_isim.strip()}' Klasörüne Taşı", type="primary"):
                    for t_id in tasinacak_idler:
                        supabase.table("firmalar").update({"alt_klasor": yeni_ak_isim.strip()}).eq("id", t_id).execute()
                    st.success(f"{len(tasinacak_idler)} firma '{yeni_ak_isim.strip()}' klasörüne taşındı!")
                    time.sleep(0.8)
                    st.rerun()

        # --- SEKME 3: TOPLU SİLME MODU ---
        with tab_sil:
            st.warning("Kalıcı olarak silmek istediğiniz firmaları aşağıdan işaretleyin:")

            def sil_hepsini_degistir():
                durum = st.session_state["sil_tumunu_sec"]
                for item in filtrelenmis:
                    st.session_state[f"sil_chk_{item['id']}"] = durum

            st.checkbox(f"☑️ Tümünü Seç ({len(filtrelenmis)} Firma)", key="sil_tumunu_sec", on_change=sil_hepsini_degistir)
            secilen_idler = []
            for f in filtrelenmis:
                etiket = f"{f['firma_adi']} ({f.get('il', '')}/{f.get('ilce', '')}) - {f.get('adres', '')}"
                if st.checkbox(etiket, key=f"sil_chk_{f['id']}"):
                    secilen_idler.append(f["id"])

            if secilen_idler:
                if st.button(f"🚨 Seçili {len(secilen_idler)} Firmayı Sil", type="primary"):
                    silme_onay_penceresi(secilen_idler, f"Seçtiğiniz {len(secilen_idler)} adet firma")

                # --- SEKME 4: AKILLI ROTA HARİTASI (KALICI HAFIZA + CANLI ADRES DÜZELTME) ---
        with tab_rota:
            ev_kayit = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_konum_ev"), None)
            is_kayit = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_konum_is"), None)

            with st.expander("⚙️ Sabit Ev ve İş Yeri Adreslerimi Ayarla / Güncelle", expanded=(not ev_kayit and not is_kayit)):
                st.caption("Buraya kaydettiğiniz adresler veritabanında kalıcı olarak saklanır ve rota planlarken doğrudan seçilebilir.")
                ay_col1, ay_col2 = st.columns(2)
                yeni_ev_adr = ay_col1.text_input("🏠 Ev Adresim:", value=ev_kayit.get("adres", "") if ev_kayit else "", placeholder="Örn: Küçükyalı Mah. Bağdat Cad. No:10 Maltepe/İstanbul")
                yeni_is_adr = ay_col2.text_input("🏢 İş Yeri Adresim:", value=is_kayit.get("adres", "") if is_kayit else "", placeholder="Örn: İmes Sanayi Sitesi B Blok Ümraniye/İstanbul")

                if st.button("💾 Ev ve İş Yeri Adreslerini Kalıcı Kaydet", key="btn_sabit_konum_kaydet"):
                    for kod_id, ad_etiket, girilen_adr in [("sabit_konum_ev", "Evim", yeni_ev_adr), ("sabit_konum_is", "İş Yerim", yeni_is_adr)]:
                        if girilen_adr.strip():
                            lat_k, lon_k = None, None
                            bul_k = tekil_harita_sorgusu(girilen_adr.strip())
                            if bul_k and bul_k[0].get("latitude"):
                                lat_k, lon_k = bul_k[0].get("latitude"), bul_k[0].get("longitude")
                            veri_k = {
                                "place_id": kod_id,
                                "firma_adi": f"SABİT KONUM - {ad_etiket}",
                                "kategori_basligi": "Sabit",
                                "bolge": "Sabit",
                                "il": "Sabit",
                                "ilce": "Sabit",
                                "alt_klasor": "Sabit",
                                "telefon": "Yok",
                                "email": "Yok",
                                "adres": girilen_adr.strip(),
                                "web_sitesi": "",
                                "enlem": lat_k,
                                "boylam": lon_k,
                                "durum": "SabitKonum",
                                "notlar": ""
                            }
                            supabase.table("firmalar").upsert([veri_k], on_conflict="place_id").execute()
                    st.success("Ev ve İş Yeri adresleriniz kalıcı olarak kaydedildi!")
                    time.sleep(0.8)
                    st.rerun()

            if "kalici_rota_idleri" not in st.session_state:
                st.session_state["kalici_rota_idleri"] = set()
            if "rota_baslangic_secim" not in st.session_state:
                st.session_state["rota_baslangic_secim"] = "Otomatik (Seçili İlk Firma)"
            if "rota_donus_secim" not in st.session_state:
                st.session_state["rota_donus_secim"] = "Dönüş Yok (Son Firmada Bitir)"

            ust_r_col1, ust_r_col2 = st.columns((3, 1))
            ust_r_col1.info("Ziyaret etmek istediğiniz firmaları işaretleyin. Rotanız siz 'Sıfırla' diyene kadar hafızada korunur:")
            if ust_r_col2.button("🗑️ Rotayı Sıfırla", type="secondary", use_container_width=True):
                st.session_state["kalici_rota_idleri"] = set()
                st.session_state["rota_baslangic_secim"] = "Otomatik (Seçili İlk Firma)"
                st.session_state["rota_donus_secim"] = "Dönüş Yok (Son Firmada Bitir)"
                for k_key in list(st.session_state.keys()):
                    if k_key.startswith("rota_chk_"):
                        st.session_state[k_key] = False
                st.rerun()

            r_cols = st.columns(2)
            for idx_r, f in enumerate(filtrelenmis):
                chk_key = f"rota_chk_{f['id']}"
                if chk_key not in st.session_state:
                    st.session_state[chk_key] = (f["id"] in st.session_state["kalici_rota_idleri"])
                etiket_r = f"📍 {f['firma_adi']} ({f.get('ilce', '')})"
                secili_mi = r_cols[idx_r % 2].checkbox(etiket_r, key=chk_key)
                if secili_mi:
                    st.session_state["kalici_rota_idleri"].add(f["id"])
                else:
                    st.session_state["kalici_rota_idleri"].discard(f["id"])

            secilen_rota_firmalari = [k for k in tum_kayitlar if k["id"] in st.session_state["kalici_rota_idleri"]]
            if len(secilen_rota_firmalari) >= 1:
                baslangic_secenekleri = ["Otomatik (Seçili İlk Firma)"]
                if ev_kayit and ev_kayit.get("enlem"):
                    baslangic_secenekleri.append("🏠 Evim")
                if is_kayit and is_kayit.get("enlem"):
                    baslangic_secenekleri.append("🏢 İş Yerim")
                baslangic_secenekleri.extend([f["firma_adi"] for f in secilen_rota_firmalari])

                donus_secenekleri = ["Dönüş Yok (Son Firmada Bitir)"]
                if ev_kayit and ev_kayit.get("enlem"):
                    donus_secenekleri.append("🏠 Evime Dön")
                if is_kayit and is_kayit.get("enlem"):
                    donus_secenekleri.append("🏢 İş Yerime Dön")

                if st.session_state["rota_baslangic_secim"] not in baslangic_secenekleri:
                    st.session_state["rota_baslangic_secim"] = "Otomatik (Seçili İlk Firma)"
                if st.session_state["rota_donus_secim"] not in donus_secenekleri:
                    st.session_state["rota_donus_secim"] = "Dönüş Yok (Son Firmada Bitir)"

                r_sec_col1, r_sec_col2 = st.columns(2)
                with r_sec_col1:
                    secilen_baslangic = st.selectbox("🚩 Başlangıç Noktası:", baslangic_secenekleri, key="rota_baslangic_secim")
                with r_sec_col2:
                    secilen_donus = st.selectbox("🏁 Dönüş / Bitiş Noktası:", donus_secenekleri, key="rota_donus_secim")

                koordinatli_duraklar = []
                for rf in secilen_rota_firmalari:
                    lat, lon = rf.get("enlem"), rf.get("boylam")
                    if lat is None or lon is None:
                        bul = tekil_harita_sorgusu(f"{rf['firma_adi']} {rf.get('adres', '')}")
                        if bul and bul[0].get("latitude"):
                            lat, lon = bul[0].get("latitude"), bul[0].get("longitude")
                            supabase.table("firmalar").update({"enlem": lat, "boylam": lon}).eq("id", rf["id"]).execute()
                    if lat is not None and lon is not None:
                        rf_kopya = dict(rf)
                        rf_kopya["enlem"] = float(lat)
                        rf_kopya["boylam"] = float(lon)
                        koordinatli_duraklar.append(rf_kopya)

                baslangic_noktasi = None
                if secilen_baslangic == "🏠 Evim" and ev_kayit:
                    baslangic_noktasi = {"id": "ev_bas", "firma_adi": "🏠 Evim (Başlangıç)", "adres": ev_kayit["adres"], "enlem": float(ev_kayit["enlem"]), "boylam": float(ev_kayit["boylam"])}
                elif secilen_baslangic == "🏢 İş Yerim" and is_kayit:
                    baslangic_noktasi = {"id": "is_bas", "firma_adi": "🏢 İş Yerim (Başlangıç)", "adres": is_kayit["adres"], "enlem": float(is_kayit["enlem"]), "boylam": float(is_kayit["boylam"])}

                donus_noktasi = None
                if secilen_donus == "🏠 Evime Dön" and ev_kayit:
                    donus_noktasi = {"id": "ev_bit", "firma_adi": "🏠 Evim (Dönüş)", "adres": ev_kayit["adres"], "enlem": float(ev_kayit["enlem"]), "boylam": float(ev_kayit["boylam"])}
                elif secilen_donus == "🏢 İş Yerime Dön" and is_kayit:
                    donus_noktasi = {"id": "is_bit", "firma_adi": "🏢 İş Yerim (Dönüş)", "adres": is_kayit["adres"], "enlem": float(is_kayit["enlem"]), "boylam": float(is_kayit["boylam"])}

                toplam_nokta_sayisi = len(koordinatli_duraklar) + (1 if baslangic_noktasi else 0) + (1 if donus_noktasi else 0)

                if toplam_nokta_sayisi >= 2 and len(koordinatli_duraklar) >= 1:
                    if baslangic_noktasi:
                        sirali_rota = [baslangic_noktasi]
                        kalanlar = list(koordinatli_duraklar)
                    else:
                        if secilen_baslangic != "Otomatik (Seçili İlk Firma)":
                            ilk_durak = next((d for d in koordinatli_duraklar if d["firma_adi"] == secilen_baslangic), koordinatli_duraklar[0])
                        else:
                            ilk_durak = koordinatli_duraklar[0]
                        sirali_rota = [ilk_durak]
                        kalanlar = [d for d in koordinatli_duraklar if d["id"] != ilk_durak["id"]]

                    while kalanlar:
                        son = sirali_rota[-1]
                        en_yakin = min(kalanlar, key=lambda x: mesafe_hesapla_km(son["enlem"], son["boylam"], x["enlem"], x["boylam"]))
                        sirali_rota.append(en_yakin)
                        kalanlar.remove(en_yakin)

                    if donus_noktasi:
                        sirali_rota.append(donus_noktasi)

                    yol_koordinatlari = []
                    toplam_yol_km = 0.0
                    toplam_sure_dk = 0
                    adim_detaylari = []

                    try:
                        koordinat_str = ";".join([f"{d['boylam']},{d['enlem']}" for d in sirali_rota])
                        osrm_url = "http://router." + f"project-osrm.org/route/v1/driving/{koordinat_str}?overview=full&geometries=geojson"
                        osrm_resp = requests.get(osrm_url, timeout=8)
                        if osrm_resp.status_code == 200 and osrm_resp.json().get("routes"):
                            route_data = osrm_resp.json()["routes"][0]
                            yol_koordinatlari = route_data["geometry"]["coordinates"]
                            toplam_yol_km = route_data["distance"] / 1000.0
                            toplam_sure_dk = int(round(route_data["duration"] / 60.0))
                            legs = route_data.get("legs", [])
                            for idx_l, leg in enumerate(legs):
                                l_km = leg["distance"] / 1000.0
                                l_dk = max(1, int(round(leg["duration"] / 60.0)))
                                adim_detaylari.append(f"**{idx_l+1}.** {sirali_rota[idx_l]['firma_adi']} ➡️ **{idx_l+2}.** {sirali_rota[idx_l+1]['firma_adi']} (`{l_km:.1f} km` • `~{l_dk} dk`)")
                    except Exception:
                        pass

                    if not yol_koordinatlari:
                        yol_koordinatlari = [[d["boylam"], d["enlem"]] for d in sirali_rota]
                        for idx_l in range(len(sirali_rota) - 1):
                            k_km = mesafe_hesapla_km(sirali_rota[idx_l]["enlem"], sirali_rota[idx_l]["boylam"], sirali_rota[idx_l+1]["enlem"], sirali_rota[idx_l+1]["boylam"])
                            toplam_yol_km += k_km
                            adim_detaylari.append(f"**{idx_l+1}.** {sirali_rota[idx_l]['firma_adi']} ➡️ **{idx_l+2}.** {sirali_rota[idx_l+1]['firma_adi']} (`{k_km:.1f} km`)")
                    sure_metni = f" | ⏱️ Tahmini Sürüş: **~{toplam_sure_dk} dk**" if toplam_sure_dk > 0 else ""
                    st.success(f"🧭 **Rota Hazır ({len(sirali_rota)} Durak)** | 🚗 Toplam Yol: **{toplam_yol_km:.1f} km**{sure_metni}")

                    with st.expander("📋 Duraklar Arası Mesafe ve Süre Detayları", expanded=True):
                        for adim in adim_detaylari:
                            st.markdown(adim)

                    gmaps_noktalar = [f"{d['enlem']},{d['boylam']}" for d in sirali_rota]
                    gmaps_url = "https://www.google." + "com/maps/dir/" + "/".join(gmaps_noktalar)
                    st.link_button("📱 Tüm Rotayı Google Haritalar Navigasyonda Aç", gmaps_url, type="primary")

                    import pydeck as pdk
                    nokta_verisi = []
                    for i, d in enumerate(sirali_rota):
                        if i == 0:
                            renk = list((46, 204, 113, 240))
                        elif i == len(sirali_rota) - 1:
                            renk = list((30, 144, 255, 240))
                        else:
                            renk = list((255, 75, 75, 240))
                        nokta_verisi.append({
                            "lat": d["enlem"],
                            "lon": d["boylam"],
                            "numara": str(i + 1),
                            "ad": f"{i+1}. {d['firma_adi']}",
                            "adres": d.get("adres", ""),
                            "renk": renk
                        })

                    yol_katmani_verisi = [{"path": yol_koordinatlari}]
                    orta_lat = sum(d["enlem"] for d in sirali_rota) / len(sirali_rota)
                    orta_lon = sum(d["boylam"] for d in sirali_rota) / len(sirali_rota)

                    st.pydeck_chart(pdk.Deck(
                        map_style="https://basemaps." + "https://cartocdn.com",
                        initial_view_state=pdk.ViewState(latitude=orta_lat, longitude=orta_lon, zoom=12, pitch=0),
                        layers=[
                            pdk.Layer(
                                "PathLayer",
                                data=yol_katmani_verisi,
                                get_path="path",
                                get_color=list((0, 102, 255, 220)),
                                width_scale=10,
                                width_min_pixels=4,
                            ),
                            pdk.Layer(
                                "ScatterplotLayer",
                                data=nokta_verisi,
                                get_position="[lon, lat]",
                                get_fill_color="renk",
                                get_radius=120,
                                radius_min_pixels=12,
                                pickable=True,
                            ),
                            pdk.Layer(
                                "TextLayer",
                                data=nokta_verisi,
                                get_position="[lon, lat]",
                                get_text="numara",
                                get_size=14,
                                get_color=list((255, 255, 255, 255)),
                                get_alignment_baseline="'center'",
                            )
                        ],
                        tooltip={"text": "{ad}\n{adres}"}
                    ))
                    st.caption("🟢 Yeşil: Başlangıç (1. Durak) | 🔴 Kırmızı: Ara Duraklar | 🔵 Mavi: Son / Dönüş Durağı")

                    with st.expander("✏️ Durak Adreslerini ve Konumlarını Düzelt (Hatalı Konum Varsa)", expanded=False):
                        st.caption("Yanlış yere giden bir firma varsa gerçek adresini veya ilçesini düzeltip 'Güncelle & Yenile' butonuna basın:")
                        for rf_duz in secilen_rota_firmalari:
                            st.markdown(f"**{rf_duz['firma_adi']}**")
                            d_c1, d_c2, d_c3 = st.columns((3, 1.5, 1.2))
                            yeni_r_adr = d_c1.text_input("Adres:", value=rf_duz.get("adres", ""), key=f"r_adr_{rf_duz['id']}", label_visibility="collapsed")
                            yeni_r_ilce = d_c2.text_input("İlçe:", value=rf_duz.get("ilce", ""), key=f"r_ic_{rf_duz['id']}", label_visibility="collapsed")
                            if d_c3.button("💾 Güncelle & Yenile", key=f"btn_r_duz_{rf_duz['id']}", use_container_width=True):
                                n_lat, n_lon = rf_duz.get("enlem"), rf_duz.get("boylam")
                                bul_yeni = tekil_harita_sorgusu(f"{rf_duz['firma_adi']} {yeni_r_adr.strip()}")
                                if not bul_yeni:
                                    bul_yeni = tekil_harita_sorgusu(yeni_r_adr.strip())
                                if bul_yeni and bul_yeni[0].get("latitude"):
                                    n_lat, n_lon = bul_yeni[0].get("latitude"), bul_yeni[0].get("longitude")
                                supabase.table("firmalar").update({
                                    "adres": yeni_r_adr.strip(),
                                    "ilce": yeni_r_ilce.strip(),
                                    "bolge": yeni_r_ilce.strip(),
                                    "enlem": n_lat,
                                    "boylam": n_lon
                                }).eq("id", rf_duz["id"]).execute()
                                st.success(f"{rf_duz['firma_adi']} güncellendi, harita yenileniyor...")
                                time.sleep(0.8)
                                st.rerun()
                else:
                    st.warning("Rota çizmek için en az 2 nokta seçilmelidir.")
        # --- SEKME 1: NORMAL FİRMA LİSTESİ, MANUEL DÜZENLEME VE AI ÖZET ---
        with tab_liste:
            for firma in filtrelenmis:
                ak_rozet = f" | 🏷️ {firma.get('alt_klasor') or 'Genel'}"
                web_bilgi = f" &nbsp;|&nbsp; 🌐 <a href='{firma['web_sitesi']}' target='_blank'>Web Sitesi</a>" if firma.get("web_sitesi") else ""
                st.markdown(
                    f"""
                    <div style="border-left: 6px solid #1E90FF; padding: 12px 15px; background-color: rgba(128, 128, 128, 0.08); border-radius: 6px; margin-bottom: 6px;">
                        <h4 style="margin:0 0 5px 0;">{firma['firma_adi']} <span style="font-size:13px; color:gray;">({firma.get('il', '')} / {firma.get('ilce', '')}{ak_rozet})</span></h4>
                        <p style="margin:0; font-size: 14px;">📍 <b>Adres:</b> {firma['adres']}</p>
                        <p style="margin:4px 0 0 0; font-size: 14px;">📞 <b>Tel:</b> {firma['telefon']} &nbsp;|&nbsp; ✉️ <b>Email:</b> {firma['email']}{web_bilgi}</p>
                    </div>
                    """,
                    unsafe_allow_html=True
                )
                
                c_not, c_ai, c_btn1, c_btn2, c_btn3 = st.columns((3.5, 1, 1, 1, 0.8))
                yeni_not = c_not.text_input("Not:", value=firma.get("notlar") or "", key=f"not_{firma['id']}", label_visibility="collapsed", placeholder="Görüşme veya firma notu...")
                
                if c_ai.button("🤖 AI Özet", key=f"btn_ai_{firma['id']}", use_container_width=True):
                    with st.spinner("Yapay zeka firmayı analiz ediyor..."):
                        web_metin = ""
                        if firma.get("web_sitesi"):
                            try:
                                w_url = firma["web_sitesi"] if firma["web_sitesi"].startswith("http") else "http://" + firma["web_sitesi"]
                                r_web = requests.get(w_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=5)
                                web_metin = re.sub(r"<[^>]+>", " ", r_web.text)
                                web_metin = re.sub(r"\s+", " ", web_metin)[:2500]
                            except Exception:
                                pass
                        ai_prompt = f"Türk işletmesi analizi yap. Firma: {firma['firma_adi']}, Konum: {firma.get('il', '')}/{firma.get('ilce', '')}, Web: {web_metin or 'Yok'}. Sadece 3 kısa madde yaz: 1. Ne İş Yapar, 2. Ölçeği, 3. İlk Görüşme Cümlesi."
                        try:
                            ai_yanit = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=ai_prompt)
                            st.session_state[f"ai_ozet_{firma['id']}"] = ai_yanit.text
                        except Exception:
                            st.session_state[f"ai_ozet_{firma['id']}"] = "AI analizi şu an oluşturulamadı."

                if c_btn1.button("💾 Kaydet", key=f"btn_not_{firma['id']}", use_container_width=True):
                    supabase.table("firmalar").update({"notlar": yeni_not}).eq("id", firma["id"]).execute()
                    st.toast("Not güncellendi!")
                
                if aktif_durum == "Kaydedildi":
                    if c_btn2.button("🤝 Görüşüldü", key=f"btn_gor_{firma['id']}", use_container_width=True):
                        supabase.table("firmalar").update({"durum": "Görüşüldü", "notlar": yeni_not}).eq("id", firma["id"]).execute()
                        st.rerun()
                else:
                    if c_btn2.button("↩️ Geri Al", key=f"btn_geri_{firma['id']}", use_container_width=True):
                        supabase.table("firmalar").update({"durum": "Kaydedildi", "notlar": yeni_not}).eq("id", firma["id"]).execute()
                        st.rerun()
                
                if c_btn3.button("🗑️ Sil", key=f"btn_sil_{firma['id']}", use_container_width=True):
                    silme_onay_penceresi([firma["id"]], f"'{firma['firma_adi']}' adlı firma")

                with st.expander("✏️ Firma Bilgilerini / Adresini Düzenle", expanded=False):
                    ed_c1, ed_c2, ed_c3 = st.columns((2, 1, 1))
                    ed_ad = ed_c1.text_input("Firma Adı:", value=firma.get("firma_adi", ""), key=f"ed_ad_{firma['id']}")
                    ed_il = ed_c2.text_input("İl:", value=firma.get("il", ""), key=f"ed_il_{firma['id']}")
                    ed_ilce = ed_c3.text_input("İlçe:", value=firma.get("ilce", ""), key=f"ed_ic_{firma['id']}")

                    ed_c4, ed_c5 = st.columns((2, 1))
                    ed_adr = ed_c4.text_input("Açık Adres:", value=firma.get("adres", ""), key=f"ed_adr_{firma['id']}")
                    ed_tel = ed_c5.text_input("Telefon:", value=firma.get("telefon", ""), key=f"ed_tel_{firma['id']}")

                    if st.button("💾 Değişiklikleri Kaydet ve Konumu Güncelle", key=f"btn_ed_{firma['id']}"):
                        u_lat, u_lon = firma.get("enlem"), firma.get("boylam")
                        if ed_adr.strip() != firma.get("adres", "").strip():
                            bul_u = tekil_harita_sorgusu(f"{ed_ad.strip()} {ed_adr.strip()}")
                            if not bul_u:
                                bul_u = tekil_harita_sorgusu(ed_adr.strip())
                            if bul_u and bul_u[0].get("latitude"):
                                u_lat, u_lon = bul_u[0].get("latitude"), bul_u[0].get("longitude")
                        supabase.table("firmalar").update({
                            "firma_adi": ed_ad.strip(),
                            "il": ed_il.strip(),
                            "ilce": ed_ilce.strip(),
                            "bolge": ed_ilce.strip(),
                            "adres": ed_adr.strip(),
                            "telefon": ed_tel.strip(),
                            "enlem": u_lat,
                            "boylam": u_lon
                        }).eq("id", firma["id"]).execute()
                        st.success("Firma bilgileri ve harita konumu güncellendi!")
                        time.sleep(0.8)
                        st.rerun()

                if st.session_state.get(f"ai_ozet_{firma['id']}"):
                    st.info(st.session_state[f"ai_ozet_{firma['id']}"])


# ==========================================
# 1. API ANAHTARLARI VE VERİTABANI BAĞLANTISI
# ==========================================
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
SERPER_KEYS_RAW = st.secrets["SERPER_API_KEY"]
SERPER_KEYS = [k.strip() for k in SERPER_KEYS_RAW.split(",") if k.strip()]
GIRIS_SIFRESI = "123456"

st.set_page_config(page_title="AI Firma Bulucu & CRM", layout="wide", page_icon="🏢")

if "giris_yapildi" not in st.session_state:
    st.session_state["giris_yapildi"] = False

if not st.session_state["giris_yapildi"]:
    st.title("🔒 Firma CRM Girişi")
    sifre = st.text_input("Uygulama Şifresini Girin:", type="password")
    if st.button("Giriş Yap"):
        if sifre == GIRIS_SIFRESI:
            st.session_state["giris_yapildi"] = True
            st.rerun()
        else:
            st.error("Hatalı şifre!")
    st.stop()

@st.cache_resource
def init_clients():
    sb: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
    ai_client = genai.Client(api_key=GEMINI_API_KEY)
    return sb, ai_client

try:
    supabase, gemini_client = init_clients()
except Exception:
    st.error("API anahtarlarını kontrol edin! Bağlantı kurulamadı.")
    st.stop()

##########   2. parca   #########
# ==========================================
# 2. TÜRKİYE 81 İL, İLÇE VE MAHALLE VERİTABANI
# ==========================================
def ascii_normalize(metin):
    """Ç/C, İ/I/ı, Ş/S, Ğ/G, Ü/U, Ö/O ve noktalama farklarını tamamen eşitler."""
    if not metin:
        return ""
    degisim = {
        "İ": "i", "I": "i", "ı": "i",
        "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g",
        "Ü": "u", "ü": "u", "Ö": "o", "ö": "o", "Ç": "c", "ç": "c"
    }
    sonuc = str(metin)
    for k, v in degisim.items():
        sonuc = sonuc.replace(k, v)
    sonuc = re.sub(r"[^a-z0-9\s]", " ", sonuc.lower())
    return re.sub(r"\s+", " ", sonuc).strip()

def tr_capitalize(metin):
    if not metin:
        return "Diğer"
    kelimeler = metin.strip().split()
    duzeltilmis = []
    for k in kelimeler:
        ilk = k[0].replace("i", "İ").replace("ı", "I").upper()
        geri = k[1:].replace("İ", "i").replace("I", "ı").lower()
        duzeltilmis.append(ilk + geri)
    return " ".join(duzeltilmis)

@st.cache_data(ttl=86400)
def turkiye_tum_il_ilceler():
    try:
        url = "https://turkiyeapi." + "dev/api/v1/provinces"
        resp = requests.get(url, timeout=8)
        if resp.status_code == 200:
            data = resp.json().get("data", [])
            sozluk = {}
            ilce_id_haritasi = {}
            for il_obj in data:
                il_adi = tr_capitalize(il_obj["name"])
                ilceler = []
                for d in il_obj.get("districts", []):
                    d_adi = tr_capitalize(d["name"])
                    ilceler.append(d_adi)
                    ilce_id_haritasi[f"{il_adi}_{d_adi}"] = d["id"]
                sozluk[il_adi] = sorted(ilceler)
            if sozluk:
                return sozluk, ilce_id_haritasi
    except Exception:
        pass
    return {
        "İstanbul": ["Kartal", "Pendik", "Tuzla", "Ümraniye", "Kadıköy", "Maltepe", "Başakşehir", "Esenyurt"],
        "Kayseri": ["Melikgazi", "Kocasinan", "Talas", "Hacılar", "İncesu", "Develi", "Yahyalı"]
    }, {}

TR_SEHIRLER, TR_ILCE_IDLER = turkiye_tum_il_ilceler()

@st.cache_data(ttl=86400)
def ilce_semtlerini_getir(il_adi, ilce_adi):
    if not il_adi or not ilce_adi or ilce_adi.startswith("Tüm İlçeler"):
        return []
    ilce_id = TR_ILCE_IDLER.get(f"{il_adi}_{ilce_adi}")
    if ilce_id:
        try:
            url = f"https://turkiyeapi." + f"dev/api/v1/districts/{ilce_id}"
            resp = requests.get(url, timeout=8)
            if resp.status_code == 200:
                mahalleler = resp.json().get("data", {}).get("neighborhoods", [])
                temiz_liste = sorted(list(set([
                    tr_capitalize(m["name"].replace("Mahallesi", "").replace("MAHALLESİ", "").strip()) 
                    for m in mahalleler if m.get("name")
                ])))
                if temiz_liste:
                    return temiz_liste
        except Exception:
            pass
    try:
        prompt = f"Türkiye {il_adi} ili {ilce_adi} ilçesinin tüm mahallelerini ve semtlerini alfabetik olarak sadece virgülle ayırarak yaz."
        res = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
        return sorted(list(set([tr_capitalize(x.strip().replace("Mahallesi", "").strip()) for x in res.text.split(",") if x.strip()])))
    except Exception:
        return []

##################  3. asagıdaki  #####################
def mesafe_hesapla_km(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return 9999.0
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def yakin_firmalari_kumele(firmalar, max_km=3.0):
    n = len(firmalar)
    ziyaret_edildi = [False] * n
    gruplar = []
    for i in range(n):
        if ziyaret_edildi[i]:
            continue
        grup = []
        kuyruk = [i]
        ziyaret_edildi[i] = True
        while kuyruk:
            curr = kuyruk.pop(0)
            grup.append(firmalar[curr])
            lat1, lon1 = firmalar[curr].get("enlem"), firmalar[curr].get("boylam")
            if lat1 is not None and lon1 is not None:
                for j in range(n):
                    if not ziyaret_edildi[j]:
                        lat2, lon2 = firmalar[j].get("enlem"), firmalar[j].get("boylam")
                        if lat2 is not None and lon2 is not None:
                            if mesafe_hesapla_km(lat1, lon1, lat2, lon2) <= max_km:
                                ziyaret_edildi[j] = True
                                kuyruk.append(j)
        gruplar.append(grup)
    return gruplar

def esnek_bolge_dogrula(adres, baslik, hedef_il, hedef_ilce, hedef_semt, semt_listesi, ozel_eslesme=False):
    """
    Nokta, taksim, posta kodu, Ç/C ve İ/I fark etmeksizin metnin tamamını kontrol eder.
    Başka şehre veya farklı semte taşmayı engeller ama yazım hatası olan kayıtları asla kaçırmaz.
    """
    tam_metin = ascii_normalize(f"{adres} {baslik}")
    norm_adres = ascii_normalize(adres)
    norm_il = ascii_normalize(hedef_il)
    norm_ilce = ascii_normalize(hedef_ilce) if not hedef_ilce.startswith("Tüm İlçeler") else ""
    norm_semt = ascii_normalize(hedef_semt) if (hedef_semt and hedef_semt != "Tüm Semtler") else ""

    # 1. Başka bir şehir adı geçiyor mu kontrol et (Örn: Kayseri ararken İstanbul veya Ankara adresi gelmişse ele)
    for diger_il in TR_SEHIRLER.keys():
        d_il_norm = ascii_normalize(diger_il)
        if d_il_norm != norm_il and len(d_il_norm) > 3:
            if re.search(rf"\b{re.escape(d_il_norm)}\b", norm_adres[-35:]):
                return False, ""

    # 2. Hedef il veya ilçe metinde geçiyor mu? (Özel isim eşleşmesi değilse il veya ilçe mutlaka bulunmalı)
    if not ozel_eslesme:
        if norm_il not in tam_metin and (not norm_ilce or norm_ilce not in tam_metin):
            return False, ""

    # 3. İlçe tespiti ve başka ilçeye taşma kontrolü
    tespit_ilce = hedef_ilce if norm_ilce else "Merkez"
    if norm_ilce:
        baska_ilce_bulundu = False
        for ic in TR_SEHIRLER.get(hedef_il, []):
            ic_norm = ascii_normalize(ic)
            if ic_norm != norm_ilce and len(ic_norm) > 3:
                if re.search(rf"\b{re.escape(ic_norm)}\b", norm_adres[-35:]):
                    baska_ilce_bulundu = True
                    break
        if baska_ilce_bulundu and norm_ilce not in norm_adres:
            return False, ""
    else:
        for ic in TR_SEHIRLER.get(hedef_il, []):
            if re.search(rf"\b{re.escape(ascii_normalize(ic))}\b", norm_adres):
                tespit_ilce = ic
                break

    # 4. Semt karışmasını önleme: Eğer semt seçildiyse ve adreste BAŞKA bir mahalle adı açıkça geçiyorsa ele!
    if norm_semt and norm_semt not in tam_metin and semt_listesi:
        for diger_sm in semt_listesi:
            d_sm_norm = ascii_normalize(diger_sm)
            if d_sm_norm != norm_semt and len(d_sm_norm) > 3:
                if re.search(rf"\b{re.escape(d_sm_norm)}\b", norm_adres):
                    return False, tespit_ilce

    return True, tespit_ilce

def web_sitesinden_email_bul(url):
    if not url:
        return "Bulunamadı"
    try:
        if not url.startswith("http"):
            url = "http://" + url
        resp = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=4)
        emails = set(re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", resp.text))
        gecerli = [e for e in emails if not e.endswith(('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'))]
        return ", ".join(list(gecerli)[:2]) if gecerli else "Bulunamadı"
    except Exception:
        return "Erişilemedi"

####### 4.asagıda ##########
def bolge_koordinat_getir(yer_adi):
    try:
        nom_url = "https://nominatim." + "openstreetmap.org/search"
        resp = requests.get(nom_url, params={"q": f"{yer_adi}, Türkiye", "format": "json", "limit": 1}, headers={"User-Agent": "FirmaCRM/1.0"}, timeout=6)
        if resp.status_code == 200 and resp.json():
            lat = resp.json()[0]["lat"]
            lon = resp.json()[0]["lon"]
            return f"@{lat},{lon},14z"
    except Exception:
        pass
    return ""

def tekil_harita_sorgusu(sorgu, sayfa=1, key_idx=0, gps_ll=""):
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    sonuclar = []

    for endpoint in ["places", "maps"]:
        url = "https://google." + f"serper.dev/{endpoint}"
        payload = {"q": sorgu, "gl": "tr", "hl": "tr"}
        if sayfa > 1:
            payload["page"] = sayfa
        if endpoint == "maps" and gps_ll:
            payload["ll"] = gps_ll
        for deneme in range(2):
            try:
                response = requests.post(url, headers=headers, json=payload, timeout=15)
                if response.status_code == 200:
                    data = response.json()
                    yerler = data.get("places", [])
                    sonuclar.extend(yerler)
                    break
                elif response.status_code in (429, 403):
                    secili_key = SERPER_KEYS[(key_idx + deneme + 1) % len(SERPER_KEYS)]
                    headers['X-API-KEY'] = secili_key
                    time.sleep(2.0)
                    st.session_state["son_api_durumu"] = f"Hata Kodu: {response.status_code} | Mesaj: {response.text[:160]}"

                else:
                    st.session_state["son_api_durumu"] = f"Hata Kodu: {response.status_code} | Mesaj: {response.text[:160]}"

            except Exception:
                time.sleep(0.5)
    return sonuclar

def google_bilgi_paneli_ara(ozel_kelime, il_adi, ilce_adi, semt_adi, key_idx=0):
    if not ozel_kelime:
        return []
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    
    hedef_konum = f"{semt_adi} {ilce_adi} {il_adi}".strip() if semt_adi else f"{ilce_adi} {il_adi}".strip()
    gps_ll = bolge_koordinat_getir(hedef_konum) or bolge_koordinat_getir(il_adi)

    bulunan_kartlar = []

    maps_url = "https://google." + "serper.dev/maps"
    sorgu_listesi = [
        ozel_kelime.strip(),
        f"{ozel_kelime.strip()} {il_adi}",
        f"{ozel_kelime.strip()} {ilce_adi} {il_adi}",
        f"{ozel_kelime.strip()} {semt_adi} {ilce_adi}",
        f"{ascii_normalize(ozel_kelime)} {ascii_normalize(il_adi)}"
    ]
    for q_map in list(dict.fromkeys([s.strip() for s in sorgu_listesi if s.strip()])):
        try:
            payload = {"q": q_map, "gl": "tr", "hl": "tr"}
            if gps_ll:
                payload["ll"] = gps_ll
            resp = requests.post(maps_url, headers=headers, json=payload, timeout=12)
            if resp.status_code == 200:
                for pl in resp.json().get("places", []):
                    pl["ozel_eslesme"] = True
                    bulunan_kartlar.append(pl)
        except Exception:
            pass

    search_url = "https://google." + "serper.dev/search"
    web_sorgulari = [
        ozel_kelime.strip(),
        f"{ozel_kelime.strip()} {il_adi}",
        f"{ozel_kelime.strip()} {ilce_adi} {il_adi}",
        f"{ozel_kelime.strip()} {semt_adi} {ilce_adi} {il_adi}"
    ]
    for q_web in list(dict.fromkeys([s.strip() for s in web_sorgulari if s.strip()])):
        try:
            resp = requests.post(search_url, headers=headers, json={"q": q_web, "gl": "tr", "hl": "tr", "location": f"{il_adi},Turkey"}, timeout=12)
            if resp.status_code == 200:
                data = resp.json()
                kg = data.get("knowledgeGraph")
                if kg and kg.get("title"):
                    bulunan_kartlar.append({
                        "cid": f"kg_{ascii_normalize(kg.get('title'))[:25]}",
                        "title": kg.get("title"),
                        "address": kg.get("address") or f"{semt_adi} {ilce_adi}/{il_adi}".strip(),
                        "phoneNumber": kg.get("phone") or "Yok",
                        "website": kg.get("website") or "",
                        "latitude": None,
                        "longitude": None,
                        "ozel_eslesme": True
                    })
                for pl in data.get("places", []):
                    pl["ozel_eslesme"] = True
                    bulunan_kartlar.append(pl)
                # Organik sonuçlarda işletme rehberi veya Yemeksepeti/Google Harita kaydı varsa onu da al
                for org in data.get("organic", []):
                    if ascii_normalize(ozel_kelime) in ascii_normalize(org.get("title", "") + " " + org.get("snippet", "")):
                        ozet = org.get("snippet", "")
                        tel_m = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                        bulunan_kartlar.append({
                            "cid": f"org_{ascii_normalize(org.get('title', ''))[:25]}",
                            "title": org.get("title", "").split("-")[0].split("|")[0].strip(),
                            "address": f"{semt_adi} {ilce_adi}/{il_adi} ({ozet[:70]}...)".strip(),
                            "phoneNumber": tel_m.group(1) if tel_m else "Yok",
                            "website": org.get("link", ""),
                            "latitude": None,
                            "longitude": None,
                            "ozel_eslesme": True
                        })
        except Exception:
            pass

    return bulunan_kartlar

#########  5. asagıda ######
def yandex_ve_ek_kaynak_ara(hedef_yer, sektor_sorgu, key_idx=0):
    url = "https://google." + "serper.dev/search"
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    
    ek_sorgular = [
        f'site:yandex.com.tr/harita "{hedef_yer}" {sektor_sorgu}',
        f'site:yandex.com.tr "{hedef_yer}" {sektor_sorgu} telefon adres',
        f'site:kompass.com "{hedef_yer}" {sektor_sorgu}',
        f'site:turkticaret.net "{hedef_yer}" {sektor_sorgu}',
        f'site:nerede360.com "{hedef_yer}" {sektor_sorgu}',
        f'site:firma-rehberi.net "{hedef_yer}" {sektor_sorgu}',
        f'"{hedef_yer}" {sektor_sorgu} telefon adres'
    ]
    bulunanlar = []
    for qs in ek_sorgular:
        for sayfa in range(1, 3):
            try:
                resp = requests.post(url, headers=headers, json={"q": qs.strip(), "gl": "tr", "hl": "tr", "num": 20, "page": sayfa}, timeout=12)
                if resp.status_code == 200:
                    organik = resp.json().get("organic", [])
                    if not organik:
                        break
                    for item in organik:
                        baslik = item.get("title", "").split("-")[0].split("|")[0].split("—")[0].strip()
                        ozet = item.get("snippet", "")
                        tel_eslesme = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                        tel = tel_eslesme.group(1) if tel_eslesme else "Yok"
                        kaynak_etiket = "[Yandex]" if "yandex" in item.get("link", "") else "[Web/Ticaret]"
                        if len(baslik) > 3 and ascii_normalize(hedef_yer.split()[0]) in ascii_normalize(baslik + " " + ozet):
                            bulunanlar.append({
                                "cid": f"ek_{ascii_normalize(baslik)[:28]}",
                                "title": f"{baslik} {kaynak_etiket}",
                                "address": f"{hedef_yer} ({ozet[:75]}...)",
                                "phoneNumber": tel,
                                "website": item.get("link", ""),
                                "latitude": None,
                                "longitude": None
                            })
                time.sleep(0.5)
            except Exception:
                pass
    return bulunanlar

def openstreetmap_firma_ara(il_adi, ilce_adi, semt_adi=""):
    try:
        aranacak = f"{semt_adi}, {ilce_adi}, {il_adi}, Türkiye" if semt_adi else f"{ilce_adi}, {il_adi}, Türkiye"
        nom_url = "https://nominatim." + "openstreetmap.org/search"
        nom_resp = requests.get(nom_url, params={"q": aranacak, "format": "json", "limit": 1}, headers={"User-Agent": "FirmaCRM/1.0"}, timeout=10)
        if nom_resp.status_code != 200 or not nom_resp.json():
            return []
        bbox = nom_resp.json()[0]["boundingbox"]
        s, n, w, e = bbox[0], bbox[1], bbox[2], bbox[3]

        overpass_url = "https://overpass-api." + "de/api/interpreter"
        query = f"""
        [out:json][timeout:30];
        (
          node["industrial"]({s},{w},{n},{e});
          way["industrial"]({s},{w},{n},{e});
          node["craft"]({s},{w},{n},{e});
          way["craft"]({s},{w},{n},{e});
          node["office"]({s},{w},{n},{e});
          way["office"]({s},{w},{n},{e});
          node["shop"]({s},{w},{n},{e});
          way["shop"]({s},{w},{n},{e});
          node["amenity"="restaurant"]({s},{w},{n},{e});
          node["amenity"="fast_food"]({s},{w},{n},{e});
          node["amenity"="cafe"]({s},{w},{n},{e});
          node["man_made"="works"]({s},{w},{n},{e});
          way["man_made"="works"]({s},{w},{n},{e});
        );
        out center;
        """
        ov_resp = requests.post(overpass_url, data={"data": query}, timeout=30)
        if ov_resp.status_code != 200:
            return []

        osm_sonuclar = []
        for el in ov_resp.json().get("elements", []):
            tags = el.get("tags", {})
            ad = tags.get("name")
            if not ad:
                continue
            lat = el.get("lat") or el.get("center", {}).get("lat")
            lon = el.get("lon") or el.get("center", {}).get("lon")
            sokak = tags.get("addr:street", "")
            no = tags.get("addr:housenumber", "")
            mah = tags.get("addr:suburb", semt_adi)
            tam_adres = f"{mah} {sokak} {no} {ilce_adi}/{il_adi}".strip()
            osm_sonuclar.append({
                "cid": f"osm_{el.get('id')}",
                "title": f"{ad} [OSM]",
                "address": tam_adres,
                "phoneNumber": tags.get("phone") or tags.get("contact:phone") or "Yok",
                "website": tags.get("website") or tags.get("contact:website") or "",
                "latitude": lat,
                "longitude": lon
            })
        return osm_sonuclar
    except Exception:
        return []

###########  6. asagıda ########
def web_rehber_firma_ara(hedef_yer, sektor_sorgu, key_idx=0):
    url = "https://google." + "serper.dev/search"
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    rehber_sorgular = [
        f'site:bulurum.com "{hedef_yer}" {sektor_sorgu}',
        f'site:yellowpages.com.tr "{hedef_yer}" {sektor_sorgu}',
        f'site:firmasec.com "{hedef_yer}" {sektor_sorgu}',
        f'site:findlocal.com.tr "{hedef_yer}" {sektor_sorgu}'
    ]
    bulunan_web_firmalar = []
    for qs in rehber_sorgular:
        for sayfa in range(1, 3):
            try:
                resp = requests.post(url, headers=headers, json={"q": qs.strip(), "gl": "tr", "hl": "tr", "num": 20, "page": sayfa}, timeout=10)
                if resp.status_code == 200:
                    organik = resp.json().get("organic", [])
                    if not organik:
                        break
                    for item in organik:
                        baslik = item.get("title", "").split("-")[0].split("|")[0].strip()
                        ozet = item.get("snippet", "")
                        tel_eslesme = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                        tel = tel_eslesme.group(1) if tel_eslesme else "Yok"
                        if len(baslik) > 3 and ascii_normalize(hedef_yer.split()[0]) in ascii_normalize(baslik + " " + ozet):
                            bulunan_web_firmalar.append({
                                "cid": f"web_{ascii_normalize(baslik)[:25]}",
                                "title": f"{baslik} [Rehber]",
                                "address": f"{hedef_yer} ({ozet[:70]}...)",
                                "phoneNumber": tel,
                                "website": item.get("link", ""),
                                "latitude": None,
                                "longitude": None
                            })
                time.sleep(0.5)
            except Exception:
                pass
    return bulunan_web_firmalar

def bolge_ic_noktalarini_getir(hedef_yer):
    try:
        prompt = f"Türkiye '{hedef_yer}' içindeki tüm sanayi sitelerini, iş merkezlerini, caddeleri, bulvarları ve ara sokakları (en fazla 40 adet) sadece virgülle ayırarak yaz. Başka kelime yazma."
        res = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
        return [x.strip() for x in res.text.split(",") if x.strip()][:40]
    except Exception:
        return []

############  7. asagıda ########
def derin_firma_ara(hedef_yer, sektor_sorgu, arama_modu="Süper Derin", alt_semtler=None, ilerleme_cubugu=None, il_adi="", ilce_adi="", semt_adi="", ozel_kelime=""):
    sorgular = []
    dev_sektor_havuzu = [
        "sanayi ticaret ltd şti", "a.ş.", "fabrika", "üretim imalat", "atölye",
        "makine", "metal", "çelik", "plastik", "kalıp", "tekstil", "konfeksiyon",
        "otomotiv", "yedek parça", "lojistik", "nakliye", "gıda", "ambalaj",
        "matbaa", "kimya", "boya", "inşaat", "yapı malzemeleri", "elektrik",
        "elektronik", "otomasyon", "yazılım", "mobilya", "ahşap", "cam",
        "mermer", "medikal", "kozmetik", "soğutma", "havalandırma", "vinç",
        "hırdavat", "demir", "alüminyum", "döküm", "kaynak", "cnc torna",
        "lazer kesim", "paketleme", "depolama", "mühendislik", "kauçuk",
        "restoran", "lokanta", "kafe", "market", "fırın", "pastane", "kasap",
        "döner", "kebap", "tantuni", "yemek", "catering", "esnaf", "ticaret", "mağaza"
    ]
    alfabe_ve_rakamlar = list("ABCDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ0123456789")

    tum_yerler = []
    gorulen_idler = set()
    gps_ll = bolge_koordinat_getir(hedef_yer) or bolge_koordinat_getir(il_adi)

    if ozel_kelime:
        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.05, text=f"'{ozel_kelime}' için GPS Mobil Harita & Bilgi Paneli kontrol ediliyor...")
        for yer in google_bilgi_paneli_ara(ozel_kelime, il_adi, ilce_adi, semt_adi, 0):
            p_id = str(yer.get("cid") or yer.get("title") + yer.get("address", ""))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        sorgular.extend([
            f"{ozel_kelime}",
            f"{ozel_kelime} {il_adi}",
            f"{ozel_kelime} {ilce_adi} {il_adi}",
            f"{ozel_kelime} {hedef_yer}",
            f"{ascii_normalize(ozel_kelime)} {ascii_normalize(hedef_yer)}"
        ])

    if "Hızlı" in arama_modu:
        if sektor_sorgu:
            sorgular.extend([f"{hedef_yer} {sektor_sorgu}", f"{hedef_yer} {sektor_sorgu} firmaları"])
        else:
            sorgular.extend([f"{hedef_yer} firmalar", f"{hedef_yer} işletmeler", f"{hedef_yer} sanayi"])
        max_sayfa = 2
        bot_sayisi = 3
        gecikme = 0.2
    elif "Yavaş" in arama_modu:
        if sektor_sorgu:
            sorgular.extend([f"{hedef_yer} {sektor_sorgu}", f"{hedef_yer} {sektor_sorgu} firmaları", f"{hedef_yer} {sektor_sorgu} işletmeleri"])
        else:
            for anahtar in dev_sektor_havuzu[:20]:
                sorgular.append(f"{hedef_yer} {anahtar}")
        max_sayfa = 3
        bot_sayisi = 3
        gecikme = 0.4
    else:
        ic_caddeler = bolge_ic_noktalarini_getir(hedef_yer)
        if sektor_sorgu:
            sorgular.extend([
                f"{hedef_yer} {sektor_sorgu}",
                f"{hedef_yer} {sektor_sorgu} firmaları",
                f"{hedef_yer} {sektor_sorgu} işletmeleri",
                f"{hedef_yer} {sektor_sorgu} dükkan mağaza",
                f"{hedef_yer} {sektor_sorgu} üretim imalat"
            ])
            for cad in ic_caddeler:
                sorgular.append(f"{cad} {hedef_yer} {sektor_sorgu}")
            for h in alfabe_ve_rakamlar:
                sorgular.append(f"{hedef_yer} {sektor_sorgu} {h}")
            if alt_semtler:
                for sm in alt_semtler[:40]:
                    sorgular.append(f"{sm} {hedef_yer} {sektor_sorgu}")
        else:
            for anahtar in dev_sektor_havuzu:
                sorgular.append(f"{hedef_yer} {anahtar}")
            for cad in ic_caddeler:
                sorgular.append(f"{cad} {hedef_yer} işletme")
                sorgular.append(f"{cad} {hedef_yer} ticaret")
            for h in alfabe_ve_rakamlar:
                sorgular.append(f"{hedef_yer} {h}")
            if alt_semtler:
                for sm in alt_semtler[:40]:
                    sorgular.append(f"{sm} {hedef_yer} işletme")
                    sorgular.append(f"{sm} {hedef_yer} ticaret")
        max_sayfa = 3
        bot_sayisi = 2
        gecikme = 0.5

    benzersiz_sorgular = list(dict.fromkeys([s.strip() for s in sorgular if s.strip()]))
    gorevler = [(s, p, idx) for idx, s in enumerate(benzersiz_sorgular) for p in range(1, max_sayfa + 1)]
    toplam_gorev = len(gorevler) + 3
    tamamlanan = 0

    yasakli_kelimeler = ["bölge müdürlüğü", "osb müdürlüğü", "yönetim kurulu", "sanayi sitesi yönetimi", "sosyal tesis"]

    def calistir_ve_bekle(s, p, k_idx):
        res = tekil_harita_sorgusu(s, p, k_idx, gps_ll=gps_ll)
        if gecikme > 0:
            time.sleep(gecikme)
        return res

    with ThreadPoolExecutor(max_workers=bot_sayisi) as executor:
        gelecek_sonuclar = {executor.submit(calistir_ve_bekle, s, p, k_idx): (s, p) for s, p, k_idx in gorevler}
        for future in as_completed(gelecek_sonuclar):
            tamamlanan += 1
            if ilerleme_cubugu is not None:
                ilerleme_cubugu.progress(min(tamamlanan / toplam_gorev, 0.90), text=f"1/4 Google Haritalar (Esnek & Mobil): {tamamlanan}/{len(gorevler)} sorgu | Ham kayıt: {len(tum_yerler)}")

            sonuclar = future.result()
            for yer in sonuclar:
                baslik_kucuk = ascii_normalize(yer.get("title", ""))
                if any(k in baslik_kucuk for k in yasakli_kelimeler):
                    continue
                if baslik_kucuk.endswith("osb") or baslik_kucuk.endswith("organize sanayi bolgesi"):
                    continue

                p_id = str(yer.get("cid") or yer.get("title") + yer.get("address", ""))
                if p_id not in gorulen_idler:
                    gorulen_idler.add(p_id)
                    tum_yerler.append(yer)

    if "Süper Derin" in arama_modu:
        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.92, text="2/4 OpenStreetMap (Açık Harita Veritabanı) taranıyor...")
        for yer in openstreetmap_firma_ara(il_adi, ilce_adi, semt_adi):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.95, text="3/4 Yandex Haritalar ve Ticaret Sicil/Oda kayıtları taranıyor...")
        for yer in yandex_ve_ek_kaynak_ara(hedef_yer, sektor_sorgu, 0):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.98, text="4/4 Türk Firma Rehberleri (Bulurum, YellowPages, Firmasec) taranıyor...")
        for yer in web_rehber_firma_ara(hedef_yer, sektor_sorgu, 0):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

    return tum_yerler

######  8. asagıda ########
# ==========================================
# 3. VERİLERİ ÇEKME VE SOL MENÜ KLASÖR AĞACI
# ==========================================
tum_kayitlar_res = supabase.table("firmalar").select("*").order("olusturulma_tarihi", desc=True).execute()
tum_kayitlar = tum_kayitlar_res.data

kayitli_liste = [k for k in tum_kayitlar if k["durum"] == "Kaydedildi"]
gorusulen_liste = [k for k in tum_kayitlar if k["durum"] == "Görüşüldü"]

for k_adi, v_deg in [("aktif_ekran", "arama"), ("secili_il", "Tümü"), ("secili_ilce", "Tümü"), ("secili_alt_klasor", "Tümü")]:
    if k_adi not in st.session_state:
        st.session_state[k_adi] = v_deg

st.sidebar.title("🧭 CRM Klasörleri")
if st.sidebar.button("🔍 Akıllı Firma Arama", use_container_width=True, type="primary" if st.session_state["aktif_ekran"] == "arama" else "secondary"):
    st.session_state["aktif_ekran"] = "arama"
    st.rerun()

def yan_menu_agaci(liste, durum_kodu, baslik_ikon, baslik_adi):
    st.sidebar.divider()
    if st.sidebar.button(f"{baslik_ikon} {baslik_adi} ({len(liste)})", use_container_width=True):
        st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": "Tümü", "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
        st.rerun()
    for il in sorted(list(set(k.get("il") or "Diğer" for k in liste))):
        il_f = [k for k in liste if (k.get("il") or "Diğer") == il]
        acik = (st.session_state["aktif_ekran"] == durum_kodu and st.session_state["secili_il"] == il)
        with st.sidebar.expander(f"🏙️ {il} ({len(il_f)})", expanded=acik):
            if st.button(f"📂 Tüm {il} ({len(il_f)})", key=f"{durum_kodu}_il_{il}", use_container_width=True):
                st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
                st.rerun()
            for ilce in sorted(list(set(k.get("ilce") or "Merkez" for k in il_f))):
                ilce_f = [k for k in il_f if (k.get("ilce") or "Merkez") == ilce]
                if st.button(f"📍 {ilce} ({len(ilce_f)})", key=f"{durum_kodu}_ic_{il}_{ilce}", use_container_width=True):
                    st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": ilce, "secili_alt_klasor": "Tümü"})
                    st.rerun()
                alt_klasorler = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in ilce_f)))
                if len(alt_klasorler) > 1 or (len(alt_klasorler) == 1 and alt_klasorler[0] != "Genel"):
                    for ak in alt_klasorler:
                        ak_cnt = len([k for k in ilce_f if (k.get("alt_klasor") or "Genel").strip() == ak])
                        if st.button(f"   └ 🏷️ {ak} ({ak_cnt})", key=f"{durum_kodu}_ak_{il}_{ilce}_{ak}", use_container_width=True):
                            st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": ilce, "secili_alt_klasor": ak})
                            st.rerun()

yan_menu_agaci(kayitli_liste, "Kaydedildi", "📁", "Kayıtlı Firmalar")
yan_menu_agaci(gorusulen_liste, "Görüşüldü", "🤝", "Görüşülen Firmalar")

########### 9. asagıda #######
# ==========================================
# 4. SAĞ EKRAN: AKILLI ARAMA SAYFASI
# ==========================================
if st.session_state["aktif_ekran"] == "arama":
    st.title("🔍 Akıllı İl / İlçe / Semt ve Sektör Bazlı Firma Keşfi")
    
    c1, c2, c3, c4 = st.columns([2, 2, 2, 2])
    with c1:
        tum_iller_listesi = ["Şehir Seçin..."] + sorted(list(TR_SEHIRLER.keys()))
        secilen_il_kutu = st.selectbox("1. Şehir (81 İl):", tum_iller_listesi)
        girilen_il = "" if secilen_il_kutu == "Şehir Seçin..." else secilen_il_kutu
    with c2:
        ilce_secenekleri = ["Tüm İlçeler (Otomatik Ayır)"] + (TR_SEHIRLER.get(girilen_il, []) if girilen_il else [])
        secilen_ilce = st.selectbox("2. İlçe Seçin:", ilce_secenekleri)
    with c3:
        semt_listesi = ilce_semtlerini_getir(girilen_il, secilen_ilce) if (girilen_il and not secilen_ilce.startswith("Tüm İlçeler")) else []
        semt_etiketi = f"3. Semt / Mahalle ({len(semt_listesi)} Mahalle):" if semt_listesi else "3. Semt / Mahalle:"
        semt_secenekleri = ["Tüm Semtler"] + semt_listesi
        secilen_semt = st.selectbox(semt_etiketi, semt_secenekleri)
    with c4:
        hazir_sektorler = ["Tümü (Genel)", "Tekstil", "Plastik", "Makine", "Metal & Çelik", "Lojistik", "Otomotiv", "Gıda", "Kimya", "İnşaat", "Yazılım", "Diğer (Manuel Yaz)"]
        secilen_sektor = st.selectbox("4. Sektör Seçin:", hazir_sektorler)
        if secilen_sektor == "Diğer (Manuel Yaz)":
            secilen_sektor = st.text_input("Sektör Adını Yazın:", placeholder="Örn: Ambalaj, Mobilya")

    ozel_anahtar_kelime = st.text_input(
        "🎯 Özel Arama Anahtar Kelimesi veya İşletme Adı (İsteğe Bağlı):",
        placeholder="Örn: tantuni gör, döner, kalıp veya doğrudan işletme adı..."
    )

    if not girilen_il:
        hedef_bolge = ""
    elif secilen_ilce.startswith("Tüm İlçeler"):
        hedef_bolge = girilen_il
    elif secilen_semt != "Tüm Semtler":
        hedef_bolge = f"{secilen_semt} {secilen_ilce} {girilen_il}"
    else:
        hedef_bolge = f"{secilen_ilce} {girilen_il}"

    col_opt1, col_opt2, col_opt3 = st.columns([2.5, 1.5, 1.5])
    with col_opt1:
        arama_modu = st.radio(
            "⚙️ Arama Modu Seçin:",
            ["⚡ Hızlı Arama", "🐢 Yavaş Arama (Dengeli)", "🚀 Süper Derin (A-Z & 0-9 + OSM + Yandex + Rehberler)"],
            index=2,
            horizontal=True
        )
    with col_opt2:
        st.write("")
        semt_adres_sarti = st.checkbox("📍 Adreste Mahalle Adı Yazsın", value=False)
    with col_opt3:
        st.write("")
        email_tara = st.checkbox("✉️ Web Sitelerinden E-posta Tara", value=False)

    if girilen_il:
        if st.button("🤖 Bölgedeki OSB ve Sanayi Sitelerini Öner"):
            with st.spinner("Sanayi bölgeleri taranıyor..."):
                try:
                    prompt = f"Türkiye '{hedef_bolge}' bölgesindeki OSB, sanayi siteleri ve '{hedef_bolge} OSB Dışı' seçeneğini sadece virgülle ayırarak yaz."
                    res = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
                    st.session_state["sanayi_onerileri"] = [x.strip() for x in res.text.split(",") if x.strip()]
                except Exception:
                    st.session_state["sanayi_onerileri"] = [f"{hedef_bolge} OSB", f"{hedef_bolge} OSB Dışı"]

    oneriler = st.session_state.get("sanayi_onerileri", [])
    secilen_sanayi = st.radio("5. Sanayi Bölgesi / Alt Filtre Seçin:", ["Tümü"] + oneriler, horizontal=True) if oneriler else ""

    ara_tiklandi = st.button("🔍 Firmaları Ara", type="primary")
    sonuc_konteyneri = st.empty()

    if ara_tiklandi:
        if not girilen_il:
            sonuc_konteyneri.warning("Lütfen listeden bir Şehir (İl) seçin.")
        else:
            st.session_state["arama_sonuclari"] = []
            st.session_state["arama_yapildi_mi"] = True
            sonuc_konteyneri.empty()

            temel_sektor = "" if secilen_sektor == "Tümü (Genel)" else secilen_sektor
            ek_kelime = ozel_anahtar_kelime.strip()
            sektor_sorgu = f"{temel_sektor} {ek_kelime}".strip()

            sanayi_sorgu = "" if secilen_sanayi in ("", "Tümü") else secilen_sanayi
            aranacak_yer = sanayi_sorgu if sanayi_sorgu else hedef_bolge
            alt_semtler_havuzu = semt_listesi if (secilen_semt == "Tüm Semtler" and not sanayi_sorgu) else []
            
            ilerleme = st.progress(0.0, text=f"'{aranacak_yer}' ({sektor_sorgu or 'Tüm Sektörler'}) için tarama başlatıldı...")
            bulunanlar = derin_firma_ara(
                aranacak_yer, 
                sektor_sorgu, 
                arama_modu=arama_modu, 
                alt_semtler=alt_semtler_havuzu, 
                ilerleme_cubugu=ilerleme,
                il_adi=girilen_il,
                ilce_adi="" if secilen_ilce.startswith("Tüm İlçeler") else secilen_ilce,
                semt_adi="" if secilen_semt == "Tüm Semtler" else secilen_semt,
                ozel_kelime=ek_kelime
            )
            ilerleme.empty()

            kayitli_idler = {item["place_id"] for item in supabase.table("firmalar").select("place_id").execute().data}
            islenmis_liste = []
            gorulen_telefonlar = set()
            gorulen_cekirdek_isimler = set()

            bulunanlar.sort(key=lambda x: (
                0 if not x.get("title", "").endswith("]") else 1,
                0 if x.get("phoneNumber") and x.get("phoneNumber") != "Yok" else 1,
                len(x.get("title", ""))
            ))

            for yer in bulunanlar:
                adres = yer.get("address", "Yok")
                firma_adi = yer.get("title", "")
                norm_adr = ascii_normalize(adres)
                ozel_eslesme_mi = yer.get("ozel_eslesme", False)
                
                gecerli_mi, tespit_ilce = esnek_bolge_dogrula(
                    adres, firma_adi, girilen_il, secilen_ilce, secilen_semt, semt_listesi, ozel_eslesme=ozel_eslesme_mi
                )
                if not gecerli_mi:
                    continue

                if semt_adres_sarti and secilen_semt != "Tüm Semtler":
                    if ascii_normalize(secilen_semt) not in norm_adr:
                        continue

                tel_ham = yer.get("phoneNumber", "Yok")
                tel_rakamlar = re.sub(r"\D", "", str(tel_ham))[-10:]
                
                temiz_ad = re.sub(r"\(.*?\)|\[.*?\]|@.*", "", firma_adi).split(",")[0].split("-")[0]
                cekirdek_ad = ascii_normalize(temiz_ad)[:22]

                if len(tel_rakamlar) == 10 and tel_rakamlar in gorulen_telefonlar:
                    continue
                if len(cekirdek_ad) >= 5 and f"{cekirdek_ad}_{ascii_normalize(tespit_ilce)}" in gorulen_cekirdek_isimler:
                    continue

                if len(tel_rakamlar) == 10:
                    gorulen_telefonlar.add(tel_rakamlar)
                if len(cekirdek_ad) >= 5:
                    gorulen_cekirdek_isimler.add(f"{cekirdek_ad}_{ascii_normalize(tespit_ilce)}")

                p_id = str(yer.get("cid") or firma_adi + adres)
                zaten_kayitli = p_id in kayitli_idler
                durum_etiketi = "🔴 KAYITLI" if zaten_kayitli else "🟢 YENİ"
                web = yer.get("website", "")
                email = (web_sitesinden_email_bul(web) if email_tara else "Taranmadı") if web else "Web Sitesi Yok"
                
                osb_mi = ("osb" in aranacak_yer.lower() and "dışı" not in aranacak_yer.lower()) or ("osb" in norm_adr) or ("organize sanayi" in norm_adr)
                if osb_mi and "(OSB)" not in firma_adi:
                    firma_adi = f"{firma_adi} (OSB)"
                
                islenmis_liste.append({
                    "Kaydet": not zaten_kayitli,
                    "Durum": durum_etiketi,
                    "place_id": p_id,
                    "Firma Adı": firma_adi,
                    "İl": girilen_il,
                    "İlçe": tespit_ilce,
                    "Telefon": tel_ham,
                    "Email": email,
                    "Adres": adres,
                    "Web Sitesi": web,
                    "enlem": yer.get("latitude"),
                    "boylam": yer.get("longitude")
                })
            st.session_state["arama_sonuclari"] = islenmis_liste
            st.session_state["son_secilen_semt"] = secilen_semt if secilen_semt != "Tüm Semtler" else ""

########### 10. asagıda #######
    with sonuc_konteyneri.container():
        if st.session_state.get("arama_yapildi_mi") and not st.session_state.get("arama_sonuclari"):
            st.error("❌ **0 Sonuç Bulundu:** Seçtiğiniz kriterlere uygun bir işletme tespit edilemedi. Özel anahtar kelimeyi kısaltarak veya semti 'Tüm Semtler' seçerek tekrar deneyebilirsiniz.")
            api_notu = st.session_state.get("son_api_durumu", "")
            if api_notu and api_notu != "OK":
                st.warning(f"⚠️ **API Teşhis Raporu:** {api_notu}")

        elif st.session_state.get("arama_sonuclari"):
            tum_sonuclar = st.session_state["arama_sonuclari"]
            
            arama_ici_filtre = st.text_input(
                "🔎 Bulunan Sonuçlar İçinde Kelime Ara (Kayıt Öncesi Süzme):",
                placeholder="Örn: inşaat, elif, tantuni, makine... (Firma adı veya adres içinde anlık süzer)",
                key="bulunan_sonuc_filtre"
            )
            
            if arama_ici_filtre.strip():
                aranan_norm = ascii_normalize(arama_ici_filtre)
                filtreli_indeksler = [
                    i for i, x in enumerate(tum_sonuclar)
                    if aranan_norm in ascii_normalize(f"{x['Firma Adı']} {x['Adres']} {x['Telefon']}")
                ]
                gosterilen_sonuclar = [tum_sonuclar[i] for i in filtreli_indeksler]
            else:
                filtreli_indeksler = list(range(len(tum_sonuclar)))
                gosterilen_sonuclar = tum_sonuclar

            yeni_sayisi = len([x for x in gosterilen_sonuclar if "YENİ" in x["Durum"]])
            st.info(f"Listelenen: **{len(gosterilen_sonuclar)}** / Toplam Bulunan: **{len(tum_sonuclar)}** işletme (**{yeni_sayisi}** tanesi yeni).")
            
            if gosterilen_sonuclar:
                df = pd.DataFrame(gosterilen_sonuclar)
                duzenlenen_df = st.data_editor(
                    df.drop(columns=["place_id", "enlem", "boylam"]),
                    column_config={
                        "Kaydet": st.column_config.CheckboxColumn("Kaydet", default=True),
                        "Durum": st.column_config.TextColumn("Durum", disabled=True),
                        "Firma Adı": st.column_config.TextColumn("Firma Adı"),
                        "İl": st.column_config.TextColumn("İl"),
                        "İlçe": st.column_config.TextColumn("İlçe"),
                        "Telefon": st.column_config.TextColumn("Telefon"),
                        "Email": st.column_config.TextColumn("Email"),
                        "Adres": st.column_config.TextColumn("Adres"),
                        "Web Sitesi": st.column_config.TextColumn("Web Sitesi")
                    },
                    use_container_width=True,
                    hide_index=True
                )
                
                mevcut_klasorler = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in tum_kayitlar)))
                varsayilan_semt_klasor = st.session_state.get("son_secilen_semt", "")
                
                k_col1, k_col2 = st.columns([2, 2])
                with k_col1:
                    secilen_mevcut_ak = st.selectbox("Kayıt Edilecek Özel Klasör Seçin:", ["Yeni Klasör Adı Yaz..."] + mevcut_klasorler, key="arama_ak_sec")
                with k_col2:
                    if secilen_mevcut_ak == "Yeni Klasör Adı Yaz...":
                        hedef_alt_klasor = st.text_input("Özel Klasör Adı Girin (Semt seçiliyse otomatik gelir):", value=varsayilan_semt_klasor, placeholder="Örn: Kiçiköy, Tantuniciler, Tekstil", key="arama_ak_yeni")
                    else:
                        hedef_alt_klasor = secilen_mevcut_ak

                if st.button("💾 Ekranda Seçili Olan Yeni Firmaları Klasöre Kaydet", type="primary"):
                    kayit_klasor_adi = hedef_alt_klasor.strip() if hedef_alt_klasor.strip() else "Genel"
                    toplu_veriler = []
                    secili_orijinal_indeksler = []

                    for tablo_idx, row in duzenlenen_df.iterrows():
                        orijinal_idx = filtreli_indeksler[tablo_idx]
                        orijinal = tum_sonuclar[orijinal_idx]
                        if row["Kaydet"] and "YENİ" in orijinal["Durum"]:
                            toplu_veriler.append({
                                "place_id": orijinal.get("place_id"),
                                "firma_adi": row["Firma Adı"],
                                "kategori_basligi": row["İl"],
                                "bolge": row["İlçe"],
                                "il": row["İl"],
                                "ilce": row["İlçe"],
                                "alt_klasor": kayit_klasor_adi,
                                "telefon": row["Telefon"],
                                "email": row["Email"],
                                "adres": row["Adres"],
                                "web_sitesi": row["Web Sitesi"],
                                "enlem": orijinal.get("enlem"),
                                "boylam": orijinal.get("boylam"),
                                "durum": "Kaydedildi",
                                "notlar": ""
                            })
                            secili_orijinal_indeksler.append(orijinal_idx)

                    if not toplu_veriler:
                        st.warning("Kaydedilecek yeni seçili firma bulunamadı.")
                    else:
                        try:
                            with st.spinner(f"{len(toplu_veriler)} adet firma toplu olarak kaydediliyor, lütfen bekleyin..."):
                                supabase.table("firmalar").upsert(toplu_veriler, on_conflict="place_id", ignore_duplicates=True).execute()
                            for o_idx in secili_orijinal_indeksler:
                                st.session_state["arama_sonuclari"][o_idx]["Durum"] = "🔴 KAYITLI"
                                st.session_state["arama_sonuclari"][o_idx]["Kaydet"] = False
                            st.success(f"{len(toplu_veriler)} adet firma '{kayit_klasor_adi}' klasörüne güvenle kaydedildi!")
                            time.sleep(1)
                            st.rerun()
                        except Exception:
                            st.error("Kayıt sırasında geçici bir bağlantı hatası oluştu, sonuçlarınız korundu. Tekrar deneyebilirsiniz.")
            else:
                st.warning("Yazdığınız kelimeyle eşleşen bir sonuç bulunamadı.")

########## # 11. asagıda ######
    st.divider()

    # ==========================================
    # MANUEL FİRMA EKLEME FORMU
    # ==========================================
    with st.expander("➕ Manuel Firma Ekle (Listede Olmayan Firmayı Kendiniz Kaydedin)", expanded=False):
        m_col1, m_col2, m_col3 = st.columns(3)
        m_il = m_col1.selectbox("Şehir (İl)*:", sorted(list(TR_SEHIRLER.keys())), key="man_il")
        m_ilce = m_col2.selectbox("İlçe*:", TR_SEHIRLER.get(m_il, ["Merkez"]), key="man_ilce")
        m_osb = m_col3.checkbox("🏭 Bu firma OSB içinde yer alıyor", value=False, key="man_osb")

        m_ak = st.text_input("Özel Klasör / Semt Adı (İsteğe Bağlı):", placeholder="Örn: Kiçiköy, Tekstil, VIP Müşteriler (Boş kalırsa 'Genel' olur)", key="man_ak")

        m_c1, m_c2 = st.columns(2)
        m_ad = m_c1.text_input("Firma Adı*:", placeholder="Örn: Tantuni Gör", key="man_ad")
        m_tel = m_c2.text_input("Telefon:", placeholder="Örn: (0352) 383 00 38", key="man_tel")

        m_c3, m_c4 = st.columns(2)
        m_email = m_c3.text_input("E-posta:", placeholder="Örn: info@firma.com", key="man_email")
        m_web = m_c4.text_input("Web Sitesi:", placeholder="Örn: https://firma.com", key="man_web")

        m_adres = st.text_input("Açık Adres (Yakınlık hesaplaması için önerilir):", placeholder="Örn: Kiçiköy, Atatürk Blv. No:109, 38280 Talas/Kayseri", key="man_adres")
        m_not = st.text_input("Başlangıç Notu (İsteğe Bağlı):", placeholder="Örn: Fuar standında görüşüldü, katalog istendi.", key="man_not")

        if st.button("💾 Manuel Firmayı Kaydet", type="primary", key="btn_man_kaydet"):
            if not m_ad.strip():
                st.warning("Lütfen en azından Firma Adını girin.")
            else:
                kayit_adi = m_ad.strip()
                if m_osb and "(OSB)" not in kayit_adi:
                    kayit_adi = f"{kayit_adi} (OSB)"
                
                lat, lon = None, None
                if m_adres.strip():
                    harita_bul = tekil_harita_sorgusu(f"{kayit_adi} {m_adres.strip()}")
                    if harita_bul and harita_bul[0].get("latitude"):
                        lat = harita_bul[0].get("latitude")
                        lon = harita_bul[0].get("longitude")

                manuel_id = f"manuel_{ascii_normalize(kayit_adi)}_{ascii_normalize(m_ilce)}"
                man_klasor = m_ak.strip() if m_ak.strip() else "Genel"
                veri = {
                    "place_id": manuel_id,
                    "firma_adi": kayit_adi,
                    "kategori_basligi": m_il,
                    "bolge": m_ilce,
                    "il": m_il,
                    "ilce": m_ilce,
                    "alt_klasor": man_klasor,
                    "telefon": m_tel.strip() or "Yok",
                    "email": m_email.strip() or "Yok",
                    "adres": m_adres.strip() or f"{m_ilce} / {m_il}",
                    "web_sitesi": m_web.strip(),
                    "enlem": lat,
                    "boylam": lon,
                    "durum": "Kaydedildi",
                    "notlar": m_not.strip()
                }
                try:
                    supabase.table("firmalar").upsert([veri], on_conflict="place_id", ignore_duplicates=True).execute()
                    st.success(f"'{kayit_adi}' başarıyla {m_il} > {m_ilce} > {man_klasor} klasörüne eklendi!")
                    time.sleep(1)
                    st.rerun()
                except Exception:
                    st.error("Kayıt sırasında bir hata oluştu.")

########### 12  parca ##
# ==========================================
# 5. SAĞ EKRAN: KLASÖR İÇERİĞİ, KELİME ARAMA, TAŞIMA VE SİLME
# ==========================================
else:
    @st.dialog("⚠️ Silme Onayı")
    def silme_onay_penceresi(silinecek_idler, aciklama):
        st.warning(f"**{aciklama}** kalıcı olarak silinecektir.")
        st.write("Bu işlem geri alınamaz. Devam etmek istiyor musunuz?")
        col_onay1, col_onay2 = st.columns(2)
        if col_onay1.button("✅ Evet, Kalıcı Olarak Sil", type="primary", use_container_width=True):
            for s_id in silinecek_idler:
                supabase.table("firmalar").delete().eq("id", s_id).execute()
            st.success("Kayıtlar başarıyla silindi!")
            st.rerun()
        if col_onay2.button("❌ Vazgeç", use_container_width=True):
            st.rerun()

    aktif_durum = st.session_state["aktif_ekran"]
    sec_il = st.session_state["secili_il"]
    sec_ilce = st.session_state["secili_ilce"]
    sec_ak = st.session_state.get("secili_alt_klasor", "Tümü")
    
    baslik_ikon = "📁 Kayıtlı Firmalar" if aktif_durum == "Kaydedildi" else "🤝 Görüşülen Firmalar"
    konum_yolu = "Tüm Şehirler" if sec_il == "Tümü" else (f"{sec_il} > Tüm İlçeler" if sec_ilce == "Tümü" else (f"{sec_il} > {sec_ilce}" if sec_ak == "Tümü" else f"{sec_il} > {sec_ilce} > 🏷️ {sec_ak}"))
    
    havuz = kayitli_liste if aktif_durum == "Kaydedildi" else gorusulen_liste
    bolge_filtrelenmis = [
        k for k in havuz 
        if (sec_il == "Tümü" or (k.get("il") or "Diğer") == sec_il)
        and (sec_ilce == "Tümü" or (k.get("ilce") or "Merkez") == sec_ilce)
        and (sec_ak == "Tümü" or (k.get("alt_klasor") or "Genel").strip() == sec_ak)
    ]

    klasor_ici_arama = st.text_input(
        f"🔍 '{konum_yolu}' İçinde Firma / Kelime Ara (Sektör ve Klasör Fark Etmeksizin):",
        placeholder="Örn: elif, inşaat, makine, 0216... (Firma adı, adres, telefon veya notlarda arar)",
        key="kayitli_kelime_arama"
    )

    if klasor_ici_arama.strip():
        aranan_k = ascii_normalize(klasor_ici_arama)
        filtrelenmis = [
            k for k in bolge_filtrelenmis
            if aranan_k in ascii_normalize(f"{k.get('firma_adi', '')} {k.get('adres', '')} {k.get('telefon', '')} {k.get('notlar', '')} {k.get('alt_klasor', '')}")
        ]
    else:
        filtrelenmis = bolge_filtrelenmis
    
    st.title(f"{baslik_ikon} | {konum_yolu} ({len(filtrelenmis)} Firma)")

########## 13. asagıda ######
    if not filtrelenmis:
        st.info("Bu aramaya veya klasöre uygun firma bulunamadı.")
    else:
        benzer_goster = st.checkbox("👯 Sadece Benzer / Mükerrer Kayıtları Göster", value=False)
        if benzer_goster:
            benzer_liste = []
            for i in range(len(filtrelenmis)):
                f1 = filtrelenmis[i]
                ad1 = ascii_normalize(re.sub(r"\(.*?\)|\[.*?\]", "", f1.get("firma_adi", "")))[:16]
                tel1 = re.sub(r"\D", "", str(f1.get("telefon", "")))[-10:]
                eslesme_var = False
                for j in range(len(filtrelenmis)):
                    if i == j:
                        continue
                    f2 = filtrelenmis[j]
                    ad2 = ascii_normalize(re.sub(r"\(.*?\)|\[.*?\]", "", f2.get("firma_adi", "")))[:16]
                    tel2 = re.sub(r"\D", "", str(f2.get("telefon", "")))[-10:]
                    if (len(tel1) == 10 and tel1 == tel2) or (len(ad1) >= 5 and ad1 == ad2):
                        eslesme_var = True
                        break
                if eslesme_var:
                    benzer_liste.append(f1)
            filtrelenmis = sorted(benzer_liste, key=lambda x: ascii_normalize(x.get("firma_adi", "")))
            st.warning(f"👯 Benzer veya aynı olan **{len(filtrelenmis)}** kayıt süzüldü.")

        tab_liste, tab_tasi, tab_sil, tab_rota = st.tabs([
            f"📋 Firma Listesi ({len(filtrelenmis)})",
            "📂 Özel Klasöre Taşı",
            "🗑️ Toplu Silme Modu",
            "🗺️ Akıllı Rota Haritası"
        ])

        # --- SEKME 2: ÖZEL KLASÖRE TAŞIMA ---
        with tab_tasi:
            st.info("Özel bir alt klasöre taşımak istediğiniz firmaları işaretleyin:")
            tasi_col1, tasi_col2 = st.columns([2, 2])
            mevcut_ak_list = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in tum_kayitlar)))
            sec_ak_hedef = tasi_col1.selectbox("Hedef Klasör Seç:", ["Yeni Klasör Oluştur..."] + mevcut_ak_list, key="tasi_ak_sec")
            if sec_ak_hedef == "Yeni Klasör Oluştur...":
                yeni_ak_isim = tasi_col2.text_input("Yeni Klasör Adı Yazın:", placeholder="Örn: Kiçiköy, Tekstil Firmaları", key="tasi_ak_yeni")
            else:
                yeni_ak_isim = sec_ak_hedef

            def tasi_hepsini_degistir():
                durum = st.session_state["tasi_tumunu_sec"]
                for item in filtrelenmis:
                    st.session_state[f"tasi_chk_{item['id']}"] = durum

            st.checkbox(f"☑️ Tümünü Seç ({len(filtrelenmis)} Firma)", key="tasi_tumunu_sec", on_change=tasi_hepsini_degistir)
            tasinacak_idler = []
            for f in filtrelenmis:
                mevcut_etiket = f.get("alt_klasor") or "Genel"
                if st.checkbox(f"{f['firma_adi']} [Mevcut: {mevcut_etiket}]", key=f"tasi_chk_{f['id']}"):
                    tasinacak_idler.append(f["id"])

            if tasinacak_idler:
                if not yeni_ak_isim.strip():
                    st.warning("Lütfen sağ kutuya hedef klasör adını yazın.")
                elif st.button(f"📂 Seçili {len(tasinacak_idler)} Firmayı '{yeni_ak_isim.strip()}' Klasörüne Taşı", type="primary"):
                    for t_id in tasinacak_idler:
                        supabase.table("firmalar").update({"alt_klasor": yeni_ak_isim.strip()}).eq("id", t_id).execute()
                    st.success(f"{len(tasinacak_idler)} firma '{yeni_ak_isim.strip()}' klasörüne taşındı!")
                    time.sleep(0.8)
                    st.rerun()

        # --- SEKME 3: TOPLU SİLME MODU ---
        with tab_sil:
            st.warning("Kalıcı olarak silmek istediğiniz firmaları aşağıdan işaretleyin:")

            def sil_hepsini_degistir():
                durum = st.session_state["sil_tumunu_sec"]
                for item in filtrelenmis:
                    st.session_state[f"sil_chk_{item['id']}"] = durum

            st.checkbox(f"☑️ Tümünü Seç ({len(filtrelenmis)} Firma)", key="sil_tumunu_sec", on_change=sil_hepsini_degistir)
            secilen_idler = []
            for f in filtrelenmis:
                etiket = f"{f['firma_adi']} ({f.get('il', '')}/{f.get('ilce', '')}) - {f.get('adres', '')}"
                if st.checkbox(etiket, key=f"sil_chk_{f['id']}"):
                    secilen_idler.append(f["id"])

            if secilen_idler:
                if st.button(f"🚨 Seçili {len(secilen_idler)} Firmayı Sil", type="primary"):
                    silme_onay_penceresi(secilen_idler, f"Seçtiğiniz {len(secilen_idler)} adet firma")

                # --- SEKME 4: AKILLI ROTA HARİTASI (EV / İŞ YERİ BAŞLANGIÇ & DÖNÜŞ DESTEKLİ) ---
        with tab_rota:
            ev_kayit = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_konum_ev"), None)
            is_kayit = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_konum_is"), None)

            with st.expander("⚙️ Sabit Ev ve İş Yeri Adreslerimi Ayarla / Güncelle", expanded=(not ev_kayit and not is_kayit)):
                st.caption("Buraya kaydettiğiniz adresler veritabanında kalıcı olarak saklanır ve rota planlarken doğrudan seçilebilir.")
                ay_col1, ay_col2 = st.columns(2)
                yeni_ev_adr = ay_col1.text_input("🏠 Ev Adresim:", value=ev_kayit.get("adres", "") if ev_kayit else "", placeholder="Örn: Küçükyalı Mah. Bağdat Cad. No:10 Maltepe/İstanbul")
                yeni_is_adr = ay_col2.text_input("🏢 İş Yeri Adresim:", value=is_kayit.get("adres", "") if is_kayit else "", placeholder="Örn: İmes Sanayi Sitesi B Blok Ümraniye/İstanbul")

                if st.button("💾 Ev ve İş Yeri Adreslerini Kalıcı Kaydet", key="btn_sabit_konum_kaydet"):
                    for kod_id, ad_etiket, girilen_adr in [("sabit_konum_ev", "Evim", yeni_ev_adr), ("sabit_konum_is", "İş Yerim", yeni_is_adr)]:
                        if girilen_adr.strip():
                            lat_k, lon_k = None, None
                            bul_k = tekil_harita_sorgusu(girilen_adr.strip())
                            if bul_k and bul_k[0].get("latitude"):
                                lat_k, lon_k = bul_k[0].get("latitude"), bul_k[0].get("longitude")
                            veri_k = {
                                "place_id": kod_id,
                                "firma_adi": f"SABİT KONUM - {ad_etiket}",
                                "kategori_basligi": "Sabit",
                                "bolge": "Sabit",
                                "il": "Sabit",
                                "ilce": "Sabit",
                                "alt_klasor": "Sabit",
                                "telefon": "Yok",
                                "email": "Yok",
                                "adres": girilen_adr.strip(),
                                "web_sitesi": "",
                                "enlem": lat_k,
                                "boylam": lon_k,
                                "durum": "SabitKonum",
                                "notlar": ""
                            }
                            supabase.table("firmalar").upsert([veri_k], on_conflict="place_id").execute()
                    st.success("Ev ve İş Yeri adresleriniz kalıcı olarak kaydedildi!")
                    time.sleep(0.8)
                    st.rerun()

            st.info("Ziyaret etmek istediğiniz firmaları işaretleyin; başlangıç ve dönüş noktanızı seçerek rotanızı oluşturun:")
            secilen_rota_firmalari = []
            r_cols = st.columns(2)
            for idx_r, f in enumerate(filtrelenmis):
                etiket_r = f"📍 {f['firma_adi']} ({f.get('ilce', '')})"
                if r_cols[idx_r % 2].checkbox(etiket_r, key=f"rota_chk_{f['id']}"):
                    secilen_rota_firmalari.append(f)

            if len(secilen_rota_firmalari) >= 1:
                baslangic_secenekleri = ["Otomatik (Seçili İlk Firma)"]
                if ev_kayit and ev_kayit.get("enlem"):
                    baslangic_secenekleri.append("🏠 Evim")
                if is_kayit and is_kayit.get("enlem"):
                    baslangic_secenekleri.append("🏢 İş Yerim")
                baslangic_secenekleri.extend([f["firma_adi"] for f in secilen_rota_firmalari])

                donus_secenekleri = ["Dönüş Yok (Son Firmada Bitir)"]
                if ev_kayit and ev_kayit.get("enlem"):
                    donus_secenekleri.append("🏠 Evime Dön")
                if is_kayit and is_kayit.get("enlem"):
                    donus_secenekleri.append("🏢 İş Yerime Dön")

                r_sec_col1, r_sec_col2 = st.columns(2)
                with r_sec_col1:
                    secilen_baslangic = st.selectbox("🚩 Başlangıç Noktası:", baslangic_secenekleri)
                with r_sec_col2:
                    secilen_donus = st.selectbox("🏁 Dönüş / Bitiş Noktası:", donus_secenekleri)

                koordinatli_duraklar = []
                for rf in secilen_rota_firmalari:
                    lat, lon = rf.get("enlem"), rf.get("boylam")
                    if lat is None or lon is None:
                        bul = tekil_harita_sorgusu(f"{rf['firma_adi']} {rf.get('adres', '')}")
                        if bul and bul[0].get("latitude"):
                            lat, lon = bul[0].get("latitude"), bul[0].get("longitude")
                            supabase.table("firmalar").update({"enlem": lat, "boylam": lon}).eq("id", rf["id"]).execute()
                    if lat is not None and lon is not None:
                        rf_kopya = dict(rf)
                        rf_kopya["enlem"] = float(lat)
                        rf_kopya["boylam"] = float(lon)
                        koordinatli_duraklar.append(rf_kopya)
                        baslangic_noktasi = None
                if secilen_baslangic == "🏠 Evim" and ev_kayit:
                    baslangic_noktasi = {"id": "ev_bas", "firma_adi": "🏠 Evim (Başlangıç)", "adres": ev_kayit["adres"], "enlem": float(ev_kayit["enlem"]), "boylam": float(ev_kayit["boylam"])}
                elif secilen_baslangic == "🏢 İş Yerim" and is_kayit:
                    baslangic_noktasi = {"id": "is_bas", "firma_adi": "🏢 İş Yerim (Başlangıç)", "adres": is_kayit["adres"], "enlem": float(is_kayit["enlem"]), "boylam": float(is_kayit["boylam"])}

                donus_noktasi = None
                if secilen_donus == "🏠 Evime Dön" and ev_kayit:
                    donus_noktasi = {"id": "ev_bit", "firma_adi": "🏠 Evim (Dönüş)", "adres": ev_kayit["adres"], "enlem": float(ev_kayit["enlem"]), "boylam": float(ev_kayit["boylam"])}
                elif secilen_donus == "🏢 İş Yerime Dön" and is_kayit:
                    donus_noktasi = {"id": "is_bit", "firma_adi": "🏢 İş Yerim (Dönüş)", "adres": is_kayit["adres"], "enlem": float(is_kayit["enlem"]), "boylam": float(is_kayit["boylam"])}

                toplam_nokta_sayisi = len(koordinatli_duraklar) + (1 if baslangic_noktasi else 0) + (1 if donus_noktasi else 0)

                if toplam_nokta_sayisi >= 2 and len(koordinatli_duraklar) >= 1:
                    if baslangic_noktasi:
                        sirali_rota = [baslangic_noktasi]
                        kalanlar = list(koordinatli_duraklar)
                    else:
                        if secilen_baslangic != "Otomatik (Seçili İlk Firma)":
                            ilk_durak = next((d for d in koordinatli_duraklar if d["firma_adi"] == secilen_baslangic), koordinatli_duraklar[0])
                        else:
                            ilk_durak = koordinatli_duraklar[0]
                        sirali_rota = [ilk_durak]
                        kalanlar = [d for d in koordinatli_duraklar if d["id"] != ilk_durak["id"]]

                    while kalanlar:
                        son = sirali_rota[-1]
                        en_yakin = min(kalanlar, key=lambda x: mesafe_hesapla_km(son["enlem"], son["boylam"], x["enlem"], x["boylam"]))
                        sirali_rota.append(en_yakin)
                        kalanlar.remove(en_yakin)

                    if donus_noktasi:
                        sirali_rota.append(donus_noktasi)

                    yol_koordinatlari = []
                    toplam_yol_km = 0.0
                    toplam_sure_dk = 0
                    adim_detaylari = []

                    try:
                        koordinat_str = ";".join([f"{d['boylam']},{d['enlem']}" for d in sirali_rota])
                        osrm_url = "http://router." + f"project-osrm.org/route/v1/driving/{koordinat_str}?overview=full&geometries=geojson"
                        osrm_resp = requests.get(osrm_url, timeout=8)
                        if osrm_resp.status_code == 200 and osrm_resp.json().get("routes"):
                            route_data = osrm_resp.json()["routes"][0]
                            yol_koordinatlari = route_data["geometry"]["coordinates"]
                            toplam_yol_km = route_data["distance"] / 1000.0
                            toplam_sure_dk = int(round(route_data["duration"] / 60.0))
                            legs = route_data.get("legs", [])
                            for idx_l, leg in enumerate(legs):
                                l_km = leg["distance"] / 1000.0
                                l_dk = max(1, int(round(leg["duration"] / 60.0)))
                                adim_detaylari.append(f"**{idx_l+1}.** {sirali_rota[idx_l]['firma_adi']} ➡️ **{idx_l+2}.** {sirali_rota[idx_l+1]['firma_adi']} (`{l_km:.1f} km` • `~{l_dk} dk`)")
                    except Exception:
                        pass

                    if not yol_koordinatlari:
                        yol_koordinatlari = [[d["boylam"], d["enlem"]] for d in sirali_rota]
                        for idx_l in range(len(sirali_rota) - 1):
                            k_km = mesafe_hesapla_km(sirali_rota[idx_l]["enlem"], sirali_rota[idx_l]["boylam"], sirali_rota[idx_l+1]["enlem"], sirali_rota[idx_l+1]["boylam"])
                            toplam_yol_km += k_km
                            adim_detaylari.append(f"**{idx_l+1}.** {sirali_rota[idx_l]['firma_adi']} ➡️ **{idx_l+2}.** {sirali_rota[idx_l+1]['firma_adi']} (`{k_km:.1f} km`)")

                    sure_metni = f" | ⏱️ Tahmini Sürüş: **~{toplam_sure_dk} dk**" if toplam_sure_dk > 0 else ""
                    st.success(f"🧭 **Rota Hazır ({len(sirali_rota)} Durak)** | 🚗 Toplam Yol: **{toplam_yol_km:.1f} km**{sure_metni}")

                    with st.expander("📋 Duraklar Arası Mesafe ve Süre Detayları", expanded=True):
                        for adim in adim_detaylari:
                            st.markdown(adim)

                    gmaps_noktalar = [f"{d['enlem']},{d['boylam']}" for d in sirali_rota]
                    gmaps_url = "https://www.google." + "com/maps/dir/" + "/".join(gmaps_noktalar)
                    st.link_button("📱 Tüm Rotayı Google Haritalar Navigasyonda Aç", gmaps_url, type="primary")

                    import pydeck as pdk
                    nokta_verisi = []
                    for i, d in enumerate(sirali_rota):
                        if i == 0:
                            renk = list((46, 204, 113, 240))
                        elif i == len(sirali_rota) - 1:
                            renk = list((30, 144, 255, 240))
                        else:
                            renk = list((255, 75, 75, 240))
                        nokta_verisi.append({
                            "lat": d["enlem"],
                            "lon": d["boylam"],
                            "numara": str(i + 1),
                            "ad": f"{i+1}. {d['firma_adi']}",
                            "adres": d.get("adres", ""),
                            "renk": renk
                        })

                    yol_katmani_verisi = [{"path": yol_koordinatlari}]
                    orta_lat = sum(d["enlem"] for d in sirali_rota) / len(sirali_rota)
                    orta_lon = sum(d["boylam"] for d in sirali_rota) / len(sirali_rota)

                    st.pydeck_chart(pdk.Deck(
                        map_style="https://basemaps." + "https://cartocdn.com",
                        initial_view_state=pdk.ViewState(latitude=orta_lat, longitude=orta_lon, zoom=12, pitch=0),
                        layers=[
                            pdk.Layer(
                                "PathLayer",
                                data=yol_katmani_verisi,
                                get_path="path",
                                get_color=list((0, 102, 255, 220)),
                                width_scale=10,
                                width_min_pixels=4,
                            ),
                            pdk.Layer(
                                "ScatterplotLayer",
                                data=nokta_verisi,
                                get_position="[lon, lat]",
                                get_fill_color="renk",
                                get_radius=120,
                                radius_min_pixels=12,
                                pickable=True,
                            ),
                            pdk.Layer(
                                "TextLayer",
                                data=nokta_verisi,
                                get_position="[lon, lat]",
                                get_text="numara",
                                get_size=14,
                                get_color=list((255, 255, 255, 255)),
                                get_alignment_baseline="'center'",
                            )
                        ],
                        tooltip={"text": "{ad}\n{adres}"}
                    ))
                    st.caption("🟢 Yeşil: Başlangıç (1. Durak) | 🔴 Kırmızı: Ara Duraklar | 🔵 Mavi: Son / Dönüş Durağı")
                else:
                    st.warning("Rota çizmek için en az 2 nokta (örneğin Ev/İş Yeri + 1 Firma veya en az 2 Firma) seçilmelidir.")


        # --- SEKME 1: NORMAL FİRMA LİSTESİ VE AI ÖZET ---
        with tab_liste:
            for firma in filtrelenmis:
                ak_rozet = f" | 🏷️ {firma.get('alt_klasor') or 'Genel'}"
                web_bilgi = f" &nbsp;|&nbsp; 🌐 <a href='{firma['web_sitesi']}' target='_blank'>Web Sitesi</a>" if firma.get("web_sitesi") else ""
                st.markdown(
                    f"""
                    <div style="border-left: 6px solid #1E90FF; padding: 12px 15px; background-color: rgba(128, 128, 128, 0.08); border-radius: 6px; margin-bottom: 6px;">
                        <h4 style="margin:0 0 5px 0;">{firma['firma_adi']} <span style="font-size:13px; color:gray;">({firma.get('il', '')} / {firma.get('ilce', '')}{ak_rozet})</span></h4>
                        <p style="margin:0; font-size: 14px;">📍 <b>Adres:</b> {firma['adres']}</p>
                        <p style="margin:4px 0 0 0; font-size: 14px;">📞 <b>Tel:</b> {firma['telefon']} &nbsp;|&nbsp; ✉️ <b>Email:</b> {firma['email']}{web_bilgi}</p>
                    </div>
                    """,
                    unsafe_allow_html=True
                )
                
                c_not, c_ai, c_btn1, c_btn2, c_btn3 = st.columns([3.5, 1, 1, 1, 0.8])
                yeni_not = c_not.text_input("Not:", value=firma.get("notlar") or "", key=f"not_{firma['id']}", label_visibility="collapsed", placeholder="Görüşme veya firma notu...")
                
                if c_ai.button("🤖 AI Özet", key=f"btn_ai_{firma['id']}", use_container_width=True):
                    with st.spinner("Yapay zeka firmayı analiz ediyor..."):
                        web_metin = ""
                        if firma.get("web_sitesi"):
                            try:
                                w_url = firma["web_sitesi"] if firma["web_sitesi"].startswith("http") else "http://" + firma["web_sitesi"]
                                r_web = requests.get(w_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=5)
                                web_metin = re.sub(r"<[^>]+>", " ", r_web.text)
                                web_metin = re.sub(r"\s+", " ", web_metin)[:2500]
                            except Exception:
                                pass
                        ai_prompt = f"Türk işletmesi analizi yap. Firma: {firma['firma_adi']}, Konum: {firma.get('il', '')}/{firma.get('ilce', '')}, Web: {web_metin or 'Yok'}. Sadece 3 kısa madde yaz: 1. Ne İş Yapar, 2. Ölçeği, 3. İlk Görüşme Cümlesi."
                        try:
                            ai_yanit = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=ai_prompt)
                            st.session_state[f"ai_ozet_{firma['id']}"] = ai_yanit.text
                        except Exception:
                            st.session_state[f"ai_ozet_{firma['id']}"] = "AI analizi şu an oluşturulamadı."

                if c_btn1.button("💾 Kaydet", key=f"btn_not_{firma['id']}", use_container_width=True):
                    supabase.table("firmalar").update({"notlar": yeni_not}).eq("id", firma["id"]).execute()
                    st.toast("Not güncellendi!")
                
                if aktif_durum == "Kaydedildi":
                    if c_btn2.button("🤝 Görüşüldü", key=f"btn_gor_{firma['id']}", use_container_width=True):
                        supabase.table("firmalar").update({"durum": "Görüşüldü", "notlar": yeni_not}).eq("id", firma["id"]).execute()
                        st.rerun()
                else:
                    if c_btn2.button("↩️ Geri Al", key=f"btn_geri_{firma['id']}", use_container_width=True):
                        supabase.table("firmalar").update({"durum": "Kaydedildi", "notlar": yeni_not}).eq("id", firma["id"]).execute()
                        st.rerun()
                
                if c_btn3.button("🗑️ Sil", key=f"btn_sil_{firma['id']}", use_container_width=True):
                    silme_onay_penceresi([firma["id"]], f"'{firma['firma_adi']}' adlı firma")

                if st.session_state.get(f"ai_ozet_{firma['id']}"):
                    st.info(st.session_state[f"ai_ozet_{firma['id']}"])
