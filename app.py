import streamlit as st
import requests
import re
import math
from supabase import create_client, Client
from google import genai
import pandas as pd

# ==========================================
# 1. API ANAHTARLARI VE VERİTABANI BAĞLANTISI
# ==========================================
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
SERPER_API_KEY = st.secrets["SERPER_API_KEY"]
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

# ==========================================
# 2. YERLEŞİK İL/İLÇE SÖZLÜĞÜ VE FONKSİYONLAR
# ==========================================
TR_SEHIRLER = {
    "İstanbul": ["Adalar", "Arnavutköy", "Ataşehir", "Avcılar", "Bağcılar", "Bahçelievler", "Bakırköy", "Başakşehir", "Bayrampaşa", "Beşiktaş", "Beykoz", "Beylikdüzü", "Beyoğlu", "Büyükçekmece", "Çatalca", "Çekmeköy", "Esenler", "Esenyurt", "Eyüpsultan", "Fatih", "Gaziosmanpaşa", "Güngören", "Kadıköy", "Kağıthane", "Kartal", "Küçükçekmece", "Maltepe", "Pendik", "Sancaktepe", "Sarıyer", "Silivri", "Sultanbeyli", "Sultangazi", "Şile", "Şişli", "Tuzla", "Ümraniye", "Üsküdar", "Zeytinburnu"],
    "Kocaeli": ["Başiskele", "Çayırova", "Darıca", "Derince", "Dilovası", "Gebze", "Gölcük", "İzmit", "Kandıra", "Karamürsel", "Kartepe", "Körfez"],
    "Gaziantep": ["Araban", "İslahiye", "Karkamış", "Nizip", "Nurdağı", "Oğuzeli", "Şahinbey", "Şehitkamil", "Yavuzeli"],
    "Ankara": ["Akyurt", "Altındağ", "Ayaş", "Bala", "Beypazarı", "Çamlıdere", "Çankaya", "Çubuk", "Elmadağ", "Etimesgut", "Evren", "Gölbaşı", "Güdül", "Haymana", "Kahramankazan", "Kalecik", "Keçiören", "Kızılcahamam", "Mamak", "Nallıhan", "Polatlı", "Pursaklar", "Sincan", "Şereflikoçhisar", "Yenimahalle"],
    "İzmir": ["Aliağa", "Balçova", "Bayındır", "Bayraklı", "Bergama", "Beydağ", "Bornova", "Buca", "Çeşme", "Çiğli", "Dikili", "Foça", "Gaziemir", "Güzelbahçe", "Karabağlar", "Karaburun", "Karşıyaka", "Kemalpaşa", "Kınık", "Kiraz", "Konak", "Menderes", "Menemen", "Narlıdere", "Ödemiş", "Seferihisar", "Selçuk", "Tire", "Torbalı", "Urla"],
    "Bursa": ["Büyükorhan", "Gemlik", "Gürsu", "Harmancık", "İnegöl", "İznik", "Karacabey", "Keles", "Kestel", "Mudanya", "Mustafakemalpaşa", "Nilüfer", "Orhaneli", "Orhangazi", "Osmangazi", "Yenişehir", "Yıldırım"],
    "Tekirdağ": ["Çerkezköy", "Çorlu", "Ergene", "Hayrabolu", "Kapaklı", "Malkara", "Marmaraereğlisi", "Muratlı", "Saray", "Süleymanpaşa", "Şarköy"]
}

def tr_lower(metin):
    return metin.replace("İ", "i").replace("I", "ı").lower()

def tr_capitalize(metin):
    if not metin:
        return "Belirsiz"
    kelimeler = metin.strip().split()
    duzeltilmis = []
    for k in kelimeler:
        ilk = k[0].replace("i", "İ").replace("ı", "I").upper()
        geri = k[1:].replace("İ", "i").replace("I", "ı").lower()
        duzeltilmis.append(ilk + geri)
    return " ".join(duzeltilmis)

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
def adresten_il_ilce_ayikla(adres, varsayilan_il="Belirsiz", varsayilan_ilce="Merkez"):
    if not adres or adres == "Yok":
        return varsayilan_il, varsayilan_ilce
    
    temiz_adres = adres.replace("Istanbul", "İstanbul").replace("Izmir", "İzmir").replace("Turkiye", "Türkiye").replace("Turkey", "Türkiye")
    adres_kucuk = tr_lower(temiz_adres)
    
    # 1. Yerleşik sözlükten ilçe ve il eşleştirme
    for il, ilceler in TR_SEHIRLER.items():
        for ilce in ilceler:
            if tr_lower(ilce) in adres_kucuk:
                return il, ilce
        if tr_lower(il) in adres_kucuk:
            return il, "Merkez"

    # 2. Adres sonundaki "İlçe/İl" veya "İlçe, İl" kalıbını yakala
    eslesme = re.search(r"([a-zA-ZçğıöşüÇĞİÖŞÜ]+)\s*[/,]\s*([a-zA-ZçğıöşüÇĞİÖŞÜ]+)", temiz_adres)
    if eslesme:
        return tr_capitalize(eslesme.group(2)), tr_capitalize(eslesme.group(1))

    return varsayilan_il, varsayilan_ilce

def ilceleri_getir(il_adi):
    il_duzgun = tr_capitalize(il_adi)
    if il_duzgun in TR_SEHIRLER:
        return TR_SEHIRLER[il_duzgun]
    prompt = f"Türkiye'nin '{il_adi}' ilinin tüm ilçelerini alfabetik olarak sadece virgülle ayırarak yaz. Örnek: Gebze, İzmit, Körfez"
    try:
        response = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
        return sorted([x.strip() for x in response.text.split(",") if x.strip()])
    except Exception:
        return []

def sanayi_onerileri_getir(bolge_metni):
    prompt = f"""
    Türkiye'nin '{bolge_metni}' bölgesindeki Organize Sanayi Bölgelerini (OSB), 
    sanayi sitelerini, tersaneleri veya ticaret merkezlerini listele. 
    Ayrıca '{bolge_metni} OSB Dışı' seçeneğini de ekle.
    Sadece virgülle ayrılmış kısa başlıklar döndür.
    """
    try:
        response = gemini_client.models.generate_content(model='gemini-2.0-flash', contents=prompt)
        return [x.strip() for x in response.text.split(",") if x.strip()]
    except Exception:
        return [f"{bolge_metni} OSB", f"{bolge_metni} Sanayi Sitesi", f"{bolge_metni} OSB Dışı"]

def web_sitesinden_email_bul(url):
    if not url:
        return "Bulunamadı"
    try:
        if not url.startswith("http"):
            url = "http://" + url
        resp = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=5)
        emails = set(re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", resp.text))
        gecerli = [e for e in emails if not e.endswith(('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'))]
        return ", ".join(list(gecerli)[:2]) if gecerli else "Bulunamadı"
    except Exception:
        return "Erişilemedi"

def haritada_firma_ara(arama_sorgusu):
    url = "https://google." + "serper.dev/places"
    payload = {"q": arama_sorgusu, "gl": "tr", "hl": "tr", "num": 20}
    headers = {'X-API-KEY': SERPER_API_KEY, 'Content-Type': 'application/json'}
    response = requests.post(url, headers=headers, json=payload)
    if response.status_code == 200:
        return response.json().get("places", [])
    return []

def kayitli_place_idleri_getir():
    res = supabase.table("firmalar").select("place_id").execute()
    return {item["place_id"] for item in res.data}
# ==========================================
# 3. VERİLERİ ÇEKME VE SOL MENÜ KLASÖR AĞACI
# ==========================================
tum_kayitlar_res = supabase.table("firmalar").select("*").order("olusturulma_tarihi", desc=True).execute()
tum_kayitlar = tum_kayitlar_res.data

kayitli_liste = [k for k in tum_kayitlar if k["durum"] == "Kaydedildi"]
gorusulen_liste = [k for k in tum_kayitlar if k["durum"] == "Görüşüldü"]

if "aktif_ekran" not in st.session_state:
    st.session_state["aktif_ekran"] = "arama"
if "secili_il" not in st.session_state:
    st.session_state["secili_il"] = "Tümü"
if "secili_ilce" not in st.session_state:
    st.session_state["secili_ilce"] = "Tümü"

st.sidebar.title("🧭 CRM Klasörleri")

if st.sidebar.button("🔍 Akıllı Firma Arama", use_container_width=True, type="primary" if st.session_state["aktif_ekran"] == "arama" else "secondary"):
    st.session_state["aktif_ekran"] = "arama"
    st.rerun()

st.sidebar.divider()

# --- SOL MENÜ: KAYITLI FİRMALAR KLASÖR AĞACI ---
if st.sidebar.button(f"📁 Kayıtlı Firmalar ({len(kayitli_liste)})", use_container_width=True):
    st.session_state["aktif_ekran"] = "Kaydedildi"
    st.session_state["secili_il"] = "Tümü"
    st.session_state["secili_ilce"] = "Tümü"
    st.rerun()

kayitli_iller = sorted(list(set(k.get("il") or "Belirsiz" for k in kayitli_liste)))
for il_adi in kayitli_iller:
    il_firmalari = [k for k in kayitli_liste if (k.get("il") or "Belirsiz") == il_adi]
    acik_mi = (st.session_state["aktif_ekran"] == "Kaydedildi" and st.session_state["secili_il"] == il_adi)
    with st.sidebar.expander(f"🏙️ {il_adi} ({len(il_firmalari)})", expanded=acik_mi):
        if st.button(f"📂 Tüm {il_adi} ({len(il_firmalari)})", key=f"kay_il_{il_adi}", use_container_width=True):
            st.session_state["aktif_ekran"] = "Kaydedildi"
            st.session_state["secili_il"] = il_adi
            st.session_state["secili_ilce"] = "Tümü"
            st.rerun()
        ilceler = sorted(list(set(k.get("ilce") or "Merkez" for k in il_firmalari)))
        for ilce_adi in ilceler:
            ilce_sayisi = len([k for k in il_firmalari if (k.get("ilce") or "Merkez") == ilce_adi])
            if st.button(f"└ 📍 {ilce_adi} ({ilce_sayisi})", key=f"kay_ilce_{il_adi}_{ilce_adi}", use_container_width=True):
                st.session_state["aktif_ekran"] = "Kaydedildi"
                st.session_state["secili_il"] = il_adi
                st.session_state["secili_ilce"] = ilce_adi
                st.rerun()

st.sidebar.divider()

# --- SOL MENÜ: GÖRÜŞÜLEN FİRMALAR KLASÖR AĞACI ---
if st.sidebar.button(f"🤝 Görüşülen Firmalar ({len(gorusulen_liste)})", use_container_width=True):
    st.session_state["aktif_ekran"] = "Görüşüldü"
    st.session_state["secili_il"] = "Tümü"
    st.session_state["secili_ilce"] = "Tümü"
    st.rerun()

gorusulen_iller = sorted(list(set(k.get("il") or "Belirsiz" for k in gorusulen_liste)))
for il_adi in gorusulen_iller:
    il_firmalari = [k for k in gorusulen_liste if (k.get("il") or "Belirsiz") == il_adi]
    acik_mi = (st.session_state["aktif_ekran"] == "Görüşüldü" and st.session_state["secili_il"] == il_adi)
    with st.sidebar.expander(f"🏙️ {il_adi} ({len(il_firmalari)})", expanded=acik_mi):
        if st.button(f"📂 Tüm {il_adi} ({len(il_firmalari)})", key=f"gor_il_{il_adi}", use_container_width=True):
            st.session_state["aktif_ekran"] = "Görüşüldü"
            st.session_state["secili_il"] = il_adi
            st.session_state["secili_ilce"] = "Tümü"
            st.rerun()
        ilceler = sorted(list(set(k.get("ilce") or "Merkez" for k in il_firmalari)))
        for ilce_adi in ilceler:
            ilce_sayisi = len([k for k in il_firmalari if (k.get("ilce") or "Merkez") == ilce_adi])
            if st.button(f"└ 📍 {ilce_adi} ({ilce_sayisi})", key=f"gor_ilce_{il_adi}_{ilce_adi}", use_container_width=True):
                st.session_state["aktif_ekran"] = "Görüşüldü"
                st.session_state["secili_il"] = il_adi
                st.session_state["secili_ilce"] = ilce_adi
                st.rerun()
# ==========================================
# 4. SAĞ EKRAN: AKILLI ARAMA SAYFASI
# ==========================================
if st.session_state["aktif_ekran"] == "arama":
    st.title("🔍 Akıllı İl / İlçe ve Sektör Bazlı Firma Keşfi")
    
    c1, c2, c3 = st.columns([2, 2, 2])
    with c1:
        girilen_il = st.text_input("1. Şehir (İl) Girin:", placeholder="Örn: İstanbul, Gaziantep, Kocaeli")
    with c2:
        if girilen_il:
            if st.session_state.get("son_il") != girilen_il.strip().lower():
                with st.spinner(f"{girilen_il} ilçeleri getiriliyor..."):
                    st.session_state["ilce_listesi"] = ilceleri_getir(girilen_il)
                    st.session_state["son_il"] = girilen_il.strip().lower()
        ilce_secenekleri = ["Tüm İlçeler (Otomatik Ayır)"] + st.session_state.get("ilce_listesi", [])
        secilen_ilce = st.selectbox("2. İlçe Seçin:", ilce_secenekleri)
    with c3:
        hazir_sektorler = ["Tümü (Genel)", "Tekstil", "Plastik", "Makine", "Metal & Çelik", "Lojistik", "Otomotiv", "Gıda", "Kimya", "İnşaat", "Yazılım", "Diğer (Manuel Yaz)"]
        secilen_sektor = st.selectbox("3. Sektör Seçin:", hazir_sektorler)
        if secilen_sektor == "Diğer (Manuel Yaz)":
            secilen_sektor = st.text_input("Sektör Adını Yazın:", placeholder="Örn: Ambalaj, Mobilya")

    hedef_bolge = girilen_il.strip() if secilen_ilce.startswith("Tüm İlçeler") else f"{secilen_ilce} {girilen_il.strip()}"
    
    if girilen_il:
        if st.button("🤖 Bölgedeki OSB ve Sanayi Sitelerini Öner"):
            with st.spinner("Sanayi bölgeleri taranıyor..."):
                st.session_state["sanayi_onerileri"] = sanayi_onerileri_getir(hedef_bolge)

    oneriler = st.session_state.get("sanayi_onerileri", [])
    secilen_sanayi = ""
    if oneriler:
        secilen_sanayi = st.radio("4. Sanayi Bölgesi / Alt Filtre Seçin:", ["Tümü"] + oneriler, horizontal=True)

    if st.button("🚀 Firmaları Ara ve E-postaları Tara", type="primary"):
        if not girilen_il.strip():
            st.warning("Lütfen en azından bir Şehir (İl) adı girin.")
        else:
            sektor_sorgu = "" if secilen_sektor == "Tümü (Genel)" else secilen_sektor
            sanayi_sorgu = "" if secilen_sanayi in ("", "Tümü") else secilen_sanayi
            arama_metni = f"{sanayi_sorgu if sanayi_sorgu else hedef_bolge} {sektor_sorgu} firmaları".strip()
            
            with st.spinner(f"'{arama_metni}' için haritalar ve web siteleri taranıyor..."):
                bulunanlar = haritada_firma_ara(arama_metni)
                kayitli_idler = kayitli_place_idleri_getir()
                
                islenmis_liste = []
                for yer in bulunanlar:
                    p_id = yer.get("cid") or yer.get("title") + yer.get("address", "")
                    durum_etiketi = "🔴 KAYITLI" if str(p_id) in kayitli_idler else "🟢 YENİ"
                    web = yer.get("website", "")
                    email = web_sitesinden_email_bul(web) if web else "Web Sitesi Yok"
                    adres = yer.get("address", "Yok")
                    firma_adi = yer.get("title", "")
                    
                    osb_mi = ("osb" in arama_metni.lower() and "dışı" not in arama_metni.lower()) or ("osb" in adres.lower()) or ("organize sanayi" in adres.lower())
                    if osb_mi and "(OSB)" not in firma_adi:
                        firma_adi = f"{firma_adi} (OSB)"
                    
                    varsayilan_il = tr_capitalize(girilen_il)
                    varsayilan_ilce = "Merkez" if secilen_ilce.startswith("Tüm İlçeler") else tr_capitalize(secilen_ilce)
                    tespit_il, tespit_ilce = adresten_il_ilce_ayikla(adres, varsayilan_il, varsayilan_ilce)
                    
                    islenmis_liste.append({
                        "Durum": durum_etiketi,
                        "place_id": str(p_id),
                        "Firma Adı": firma_adi,
                        "İl": tespit_il,
                        "İlçe": tespit_ilce,
                        "Telefon": yer.get("phoneNumber", "Yok"),
                        "Email": email,
                        "Adres": adres,
                        "Web Sitesi": web,
                        "enlem": yer.get("latitude"),
                        "boylam": yer.get("longitude")
                    })
                st.session_state["arama_sonuclari"] = islenmis_liste

    if "arama_sonuclari" in st.session_state and st.session_state["arama_sonuclari"]:
        sonuclar = st.session_state["arama_sonuclari"]
        df = pd.DataFrame(sonuclar)
        yeni_sayisi = len([x for x in sonuclar if "YENİ" in x["Durum"]])
        st.info(f"Toplam **{len(sonuclar)}** firma bulundu. Bunların **{yeni_sayisi}** tanesi yeni.")
        st.dataframe(df.drop(columns=["place_id", "enlem", "boylam"]), use_container_width=True)
        
        if st.button("💾 Sadece Yeni Firmaları İlgili İl/İlçe Klasörlerine Kaydet", type="primary"):
            eklenen = 0
            for item in sonuclar:
                if "YENİ" in item["Durum"]:
                    veri = {
                        "place_id": item["place_id"],
                        "firma_adi": item["Firma Adı"],
                        "kategori_basligi": item["İl"],
                        "bolge": item["İlce"],
                        "il": item["İl"],
                        "ilce": item["İlçe"],
                        "telefon": item["Telefon"],
                        "email": item["Email"],
                        "adres": item["Adres"],
                        "web_sitesi": item["Web Sitesi"],
                        "enlem": item["enlem"],
                        "boylam": item["boylam"],
                        "durum": "Kaydedildi",
                        "notlar": ""
                    }
                    supabase.table("firmalar").insert(veri).execute()
                    eklenen += 1
            st.success(f"{eklenen} adet yeni firma otomatik olarak İl ve İlçe klasörlerine kaydedildi!")
            for item in st.session_state["arama_sonuclari"]:
                item["Durum"] = "🔴 KAYITLI"
            st.rerun()
# ==========================================
# 5. SAĞ EKRAN: KLASÖR İÇERİĞİ VE LOKASYON GRUPLAMA
# ==========================================
else:
    aktif_durum = st.session_state["aktif_ekran"]
    sec_il = st.session_state["secili_il"]
    sec_ilce = st.session_state["secili_ilce"]
    
    baslik_ikon = "📁 Kayıtlı Firmalar" if aktif_durum == "Kaydedildi" else "🤝 Görüşülen Firmalar"
    konum_yolu = "Tüm Şehirler" if sec_il == "Tümü" else (f"{sec_il} > Tüm İlçeler" if sec_ilce == "Tümü" else f"{sec_il} > {sec_ilce}")
    
    havuz = kayitli_liste if aktif_durum == "Kaydedildi" else gorusulen_liste
    filtrelenmis = [
        k for k in havuz 
        if (sec_il == "Tümü" or (k.get("il") or "Belirsiz") == sec_il)
        and (sec_ilce == "Tümü" or (k.get("ilce") or "Merkez") == sec_ilce)
    ]
    
    st.title(f"{baslik_ikon} | {konum_yolu} ({len(filtrelenmis)} Firma)")

    belirsiz_kayitlar = [k for k in tum_kayitlar if not k.get("il") or k.get("il") in ("Belirsiz", "")]
    if belirsiz_kayitlar:
        if st.button(f"🗂️ Belirsiz {len(belirsiz_kayitlar)} Kaydı Otomatik İl/İlçe Klasörlerine Dağıt", type="primary"):
            with st.spinner("Firmaların adresleri analiz edilip klasörlere ayrılıyor..."):
                guncellenen = 0
                for bk in belirsiz_kayitlar:
                    adres_metni = bk.get("adres", "")
                    t_il, t_ilce = adresten_il_ilce_ayikla(adres_metni, "Belirsiz", "Merkez")
                    
                    if t_il == "Belirsiz" and bk.get("kategori_basligi"):
                        t_il, t_ilce = adresten_il_ilce_ayikla(bk.get("kategori_basligi", ""), tr_capitalize(bk.get("kategori_basligi")), "Merkez")
                    
                    if t_il != "Belirsiz":
                        supabase.table("firmalar").update({"il": t_il, "ilce": t_ilce}).eq("id", bk["id"]).execute()
                        guncellenen += 1
                
                if guncellenen > 0:
                    st.success(f"Harika! {guncellenen} firma başarıyla İl ve İlçe klasörlerine dağıtıldı!")
                    st.rerun()
                else:
                    st.error(f"Ayrıştırma yapılamadı. Örnek adres formatı: {belirsiz_kayitlar[0].get('adres')}")

    if not filtrelenmis:
        st.info("Bu klasörde henüz firma bulunmuyor.")
    else:
        lokasyon_sirala = st.checkbox("📍 Mevcut Klasörü Lokasyona Göre Listele (3 km ve altı yakın firmaları grupla)", value=False)
        renk_paleti = ["#FF4B4B", "#1E90FF", "#2ECC71", "#F39C12", "#9B59B6", "#00CED1", "#E91E63", "#FF7F50"]
        
        gruplar = yakin_firmalari_kumele(filtrelenmis, max_km=3.0) if lokasyon_sirala else [[f] for f in filtrelenmis]
        renk_idx = 0
        
        for grup in gruplar:
            yakin_grup_mu = lokasyon_sirala and len(grup) > 1
            bar_rengi = renk_paleti[renk_idx % len(renk_paleti)] if yakin_grup_mu else "#CCCCCC"
            if yakin_grup_mu:
                renk_idx += 1

            for firma in grup:
                yakinlik_notu = ""
                if yakin_grup_mu:
                    digerleri = []
                    for diger in grup:
                        if diger["id"] != firma["id"]:
                            km = mesafe_hesapla_km(firma.get("enlem"), firma.get("boylam"), diger.get("enlem"), diger.get("boylam"))
                            if km <= 3.0:
                                digerleri.append(f"{diger['firma_adi']} ({km:.1f} km)")
                    yakinlik_notu = "🔗 Yakın Rota Grubu: " + (" | ".join(digerleri) if digerleri else "Aynı 3 km Zincirinde")

                st.markdown(
                    f"""
                    <div style="border-left: 8px solid {bar_rengi}; padding: 12px 15px; background-color: rgba(128, 128, 128, 0.08); border-radius: 6px; margin-bottom: 6px;">
                        <h4 style="margin:0 0 5px 0;">{firma['firma_adi']} <span style="font-size:13px; color:gray;">({firma.get('il', '')} / {firma.get('ilce', '')})</span></h4>
                        <p style="margin:0; font-size: 14px;">📍 <b>Adres:</b> {firma['adres']}</p>
                        <p style="margin:4px 0 0 0; font-size: 14px;">📞 <b>Tel:</b> {firma['telefon']} &nbsp;|&nbsp; ✉️ <b>Email:</b> {firma['email']}</p>
                        <p style="margin:6px 0 0 0; color:{bar_rengi}; font-weight:600; font-size:13px;">{yakinlik_notu}</p>
                    </div>
                    """,
                    unsafe_allow_html=True
                )
                
                c_not, c_btn1, c_btn2 = st.columns([4, 1, 1])
                yeni_not = c_not.text_input("Not:", value=firma.get("notlar") or "", key=f"not_{firma['id']}", label_visibility="collapsed", placeholder="Görüşme veya firma notu...")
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
