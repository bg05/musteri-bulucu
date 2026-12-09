import streamlit as st
import requests
import re
import math
from bs4 import BeautifulSoup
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
# 2. YARDIMCI FONKSİYONLAR (AI, MESAFE & KÜMELEME)
# ==========================================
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
def bolge_sanayi_onerileri_getir(bolge_adi):
    prompt = f"""
    Türkiye'nin '{bolge_adi}' bölgesi veya ilçesindeki Organize Sanayi Bölgelerini (OSB), 
    sanayi sitelerini, tersaneleri veya ticaret merkezlerini listele. 
    Ayrıca '{bolge_adi} OSB Dışı Firmalar' seçeneğini de ekle.
    Sadece virgülle ayrılmış kısa başlıklar döndür.
    """
    try:
        response = gemini_client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        return [x.strip() for x in response.text.split(",") if x.strip()]
    except Exception:
        return [f"{bolge_adi} OSB", f"{bolge_adi} Sanayi Sitesi", f"{bolge_adi} OSB Dışı"]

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
# 3. ARAYÜZ VE SAYFA YÖNETİMİ
# ==========================================
tum_kayitlar_res = supabase.table("firmalar").select("*").order("olusturulma_tarihi", desc=True).execute()
tum_kayitlar = tum_kayitlar_res.data
kayitli_sayisi = len([k for k in tum_kayitlar if k["durum"] == "Kaydedildi"])
gorusulen_sayisi = len([k for k in tum_kayitlar if k["durum"] == "Görüşüldü"])

st.sidebar.title("🧭 Menü")
sayfa = st.sidebar.radio(
    "Bölüm Seçin:", 
    [
        "🔍 Akıllı Firma Arama", 
        f"📁 Kayıtlı Firmalar ({kayitli_sayisi})", 
        f"🤝 Görüşülen Firmalar ({gorusulen_sayisi})"
    ]
)

if sayfa == "🔍 Akıllı Firma Arama":
    st.title("🔍 Yapay Zeka Destekli Firma Keşfi")
    
    col1, col2 = st.columns([2, 2])
    with col1:
        bolge = st.text_input("1. Ana Bölge / İlçe (Kayıt Başlığı Olur):", placeholder="Örn: Tuzla, Gebze, İkitelli")
    with col2:
        sektor = st.text_input("2. Sektör / İş Kolu (İsteğe Bağlı):", placeholder="Örn: Tekstil, Makine, Lojistik")

    if bolge:
        if st.button("🤖 Yapay Zekadan Sanayi Bölgesi Önerileri Al"):
            with st.spinner("Bölgedeki sanayi alanları analiz ediliyor..."):
                st.session_state["oneriler"] = bolge_sanayi_onerileri_getir(bolge)

    oneriler = st.session_state.get("oneriler", [])
    st.subheader("3. Detaylı Arama Alanı Seçin veya Yazın")
    secilen_detay = st.radio("Yapay Zeka Önerileri:", oneriler, horizontal=True) if oneriler else ""
    arama_alani = st.text_input("Arama Yapılacak Tam Bölge / Sanayi:", value=secilen_detay if secilen_detay else bolge)

    if st.button("🚀 Firmaları Ara ve E-postaları Tara", type="primary"):
        if not arama_alani:
            st.warning("Lütfen bir bölge adı girin.")
        else:
            ana_baslik = bolge.strip().capitalize() if bolge.strip() else arama_alani.strip().capitalize()
            sorgu = f"{arama_alani} {sektor} firmaları".strip()
            
            with st.spinner(f"'{sorgu}' için haritalar ve web siteleri taranıyor..."):
                bulunanlar = haritada_firma_ara(sorgu)
                kayitli_idler = kayitli_place_idleri_getir()
                
                islenmis_liste = []
                for yer in bulunanlar:
                    p_id = yer.get("cid") or yer.get("title") + yer.get("address", "")
                    durum_etiketi = "🔴 KAYITLI" if str(p_id) in kayitli_idler else "🟢 YENİ"
                    web = yer.get("website", "")
                    email = web_sitesinden_email_bul(web) if web else "Web Sitesi Yok"
                    adres = yer.get("address", "Yok")
                    firma_adi = yer.get("title", "")
                    
                    osb_mi = ("osb" in arama_alani.lower() and "dışı" not in arama_alani.lower()) or ("osb" in adres.lower()) or ("organize sanayi" in adres.lower())
                    if osb_mi and "(OSB)" not in firma_adi:
                        firma_adi = f"{firma_adi} (OSB)"
                    
                    islenmis_liste.append({
                        "Durum": durum_etiketi,
                        "place_id": str(p_id),
                        "Firma Adı": firma_adi,
                        "Ana Başlık": ana_baslik,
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
        st.info(f"Toplam **{len(sonuclar)}** firma bulundu. Bunların **{yeni_sayisi}** tanesi veritabanında yok (Yeni).")
        st.dataframe(df.drop(columns=["place_id", "enlem", "boylam"]), use_container_width=True)
        
        if st.button("💾 Sadece Yeni Firmaları Buluta Kaydet", type="primary"):
            eklenen = 0
            for item in sonuclar:
                if "YENİ" in item["Durum"]:
                    veri = {
                        "place_id": item["place_id"],
                        "firma_adi": item["Firma Adı"],
                        "kategori_basligi": item["Ana Başlık"],
                        "bolge": item["Ana Başlık"],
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
            st.success(f"{eklenen} adet yeni firma '{sonuclar[0]['Ana Başlık']}' başlığı altına kaydedildi!")
            for item in st.session_state["arama_sonuclari"]:
                item["Durum"] = "🔴 KAYITLI"
            st.rerun()
elif sayfa.startswith("📁 Kayıtlı Firmalar"):
    st.title(f"📁 Kayıtlı Firmalar Portföyü (Toplam: {kayitli_sayisi})")
    
    kayitlar = [k for k in tum_kayitlar if k["durum"] == "Kaydedildi"]
    
    if not kayitlar:
        st.info("Henüz kaydedilmiş firma bulunmuyor.")
    else:
        eksik_konumlar = [k for k in kayitlar if k.get("enlem") is None]
        if eksik_konumlar:
            if st.button(f"📍 Koordinatı Eksik {len(eksik_konumlar)} Firmanın Konumunu Haritadan Bul"):
                with st.spinner("Eksik koordinatlar güncelleniyor..."):
                    for ek in eksik_konumlar:
                        sonuc = haritada_firma_ara(f"{ek['firma_adi']} {ek['adres']}")
                        if sonuc and sonuc[0].get("latitude"):
                            supabase.table("firmalar").update({
                                "enlem": sonuc[0].get("latitude"),
                                "boylam": sonuc[0].get("longitude")
                            }).eq("id", ek["id"]).execute()
                    st.success("Konumlar güncellendi!")
                    st.rerun()

        col_f1, col_f2 = st.columns([2, 2])
        with col_f1:
            bolgeler = sorted(list(set(k["kategori_basligi"] for k in kayitlar)))
            secili_bolge = st.selectbox("Bölge Başlığı Filtrele:", ["Tümü"] + bolgeler)
        with col_f2:
            st.write("")
            lokasyon_sirala = st.checkbox("📍 Lokasyona Göre Listele (3 km ve altı yakın firmaları grupla)", value=True)
        
        renk_paleti = ["#FF4B4B", "#1E90FF", "#2ECC71", "#F39C12", "#9B59B6", "#00CED1", "#E91E63", "#FF7F50"]

        for b_adi in bolgeler:
            if secili_bolge != "Tümü" and secili_bolge != b_adi:
                continue
                
            bolge_firmalari = [k for k in kayitlar if k["kategori_basligi"] == b_adi]
            
            with st.expander(f"📍 {b_adi} ({len(bolge_firmalari)} Firma)", expanded=True):
                if lokasyon_sirala:
                    gruplar = yakin_firmalari_kumele(bolge_firmalari, max_km=3.0)
                else:
                    gruplar = [[f] for f in bolge_firmalari]

                renk_idx = 0
                for grup in gruplar:
                    yakin_grup_mu = lokasyon_sirala and len(grup) > 1
                    bar_rengi = renk_paleti[renk_idx % len(renk_paleti)] if yakin_grup_mu else "#CCCCCC"
                    if yakin_grup_mu:
                        renk_idx += 1

                    for idx, firma in enumerate(grup):
                        yakinlik_notu = ""
                        if yakin_grup_mu:
                            digerleri = []
                            for diger in grup:
                                if diger["id"] != firma["id"]:
                                    km = mesafe_hesapla_km(firma.get("enlem"), firma.get("boylam"), diger.get("enlem"), diger.get("boylam"))
                                    if km <= 3.0:
                                        digerleri.append(f"{diger['firma_adi']} ({km:.1f} km)")
                            yakinlik_notu = f"🔗 **Yakın Rota Grubu:** " + (" | ".join(digerleri) if digerleri else "Aynı 3 km Zincirinde")

                        st.markdown(
                            f"""
                            <div style="border-left: 8px solid {bar_rengi}; padding: 12px 15px; background-color: rgba(128, 128, 128, 0.08); border-radius: 6px; margin-bottom: 6px;">
                                <h4 style="margin:0 0 5px 0;">{firma['firma_adi']}</h4>
                                <p style="margin:0; font-size: 14px;">📍 <b>Adres:</b> {firma['adres']}</p>
                                <p style="margin:4px 0 0 0; font-size: 14px;">📞 <b>Tel:</b> {firma['telefon']} &nbsp;|&nbsp; ✉️ <b>Email:</b> {firma['email']}</p>
                                {f'<p style="margin:6px 0 0 0; color:{bar_rengi}; font-weight:600; font-size:13px;">{yakinlik_notu}</p>' if yakinlik_notu else ''}
                            </div>
                            """,
                            unsafe_allow_html=True
                        )
                        
                        c_not, c_btn1, c_btn2 = st.columns([4, 1, 1])
                        yeni_not = c_not.text_input("Firma Notu:", value=firma.get("notlar") or "", key=f"not_{firma['id']}", label_visibility="collapsed", placeholder="Firma ile ilgili not ekleyin...")
                        if c_btn1.button("💾 Kaydet", key=f"btn_not_{firma['id']}", use_container_width=True):
                            supabase.table("firmalar").update({"notlar": yeni_not}).eq("id", firma["id"]).execute()
                            st.toast("Not güncellendi!")
                        if c_btn2.button("🤝 Görüşüldü", key=f"btn_gor_{firma['id']}", use_container_width=True):
                            supabase.table("firmalar").update({"durum": "Görüşüldü", "notlar": yeni_not}).eq("id", firma["id"]).execute()
                            st.rerun()

elif sayfa.startswith("🤝 Görüşülen Firmalar"):
    st.title(f"🤝 Görüşülen Firmalar ve Takip (Toplam: {gorusulen_sayisi})")
    gorusulenler = [k for k in tum_kayitlar if k["durum"] == "Görüşüldü"]
    
    if not gorusulenler:
        st.info("Henüz görüşülenler listesine aktarılmış firma yok.")
    else:
        for firma in gorusulenler:
            with st.container(border=True):
                c1, c2 = st.columns([3, 2])
                with c1:
                    st.markdown(f"### {firma['firma_adi']} `({firma['kategori_basligi']})`")
                    st.write(f"📞 **Tel:** {firma['telefon']} | ✉️ **Email:** {firma['email']}")
                    st.write(f"📍 **Adres:** {firma['adres']}")
                with c2:
                    gorusme_notu = st.text_area("Görüşme Detayları ve Notlar:", value=firma.get("notlar") or "", key=f"gnot_{firma['id']}", height=100)
                    b1, b2 = st.columns(2)
                    if b1.button("💾 Notu Güncelle", key=f"gbtn_{firma['id']}"):
                        supabase.table("firmalar").update({"notlar": gorusme_notu}).eq("id", firma["id"]).execute()
                        st.toast("Görüşme notu kaydedildi!")
                    if b2.button("↩️ Kayıtlılara Al", key=f"geri_{firma['id']}"):
                        supabase.table("firmalar").update({"durum": "Kaydedildi"}).eq("id", firma["id"]).execute()
                        st.rerun()
