from concurrent.futures import ThreadPoolExecutor, as_completed
from supabase import create_client, Client
from google import genai
import pandas as pd

SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
SERPER_KEYS_RAW = st.secrets["SERPER_API_KEY"]
SERPER_KEYS = [k.strip() for k in SERPER_KEYS_RAW.split(",") if k.strip()]
OPENROUTER_API_KEY = st.secrets.get("OPENROUTER_API_KEY", "").strip()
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
    ai_client = genai.Client(api_key=GEMINI_API_KEY, vertexai=True)
    return sb, ai_client

try:
    supabase, gemini_client = init_clients()
except Exception:
    st.error("API anahtarlarını kontrol edin! Bağlantı kurulamadı.")
    st.stop()


# 2. PARÇA
def gemini_ile_yanit_uret(prompt_metni):
    anahtar = GEMINI_API_KEY.strip().replace('"', '').replace("'", "")
    basliklar = {"Content-Type": "application/json", "x-goog-api-key": anahtar}
    t_gemini = "https://generativelanguage.googleapis." + "com/v1beta/models"
    t_vertex = "https://aiplatform.googleapis." + "com/v1/publishers/google/models"

    aktif_modeller = []
    try:
        liste_resp = requests.get(t_gemini, headers=basliklar, timeout=10)
        if liste_resp.status_code == 200:
            for m in liste_resp.json().get("models", []):
                m_ad = m.get("name", "").replace("models/", "")
                if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in m_ad.lower() and "lite" not in m_ad.lower():
                    aktif_modeller.append(f"{t_gemini}/{m_ad}:generateContent")
    except Exception:
        pass

    yedekler = [
        f"{t_gemini}/gemini-3-flash:generateContent",
        f"{t_gemini}/gemini-3-flash-preview:generateContent",
        f"{t_gemini}/gemini-2.5-flash:generateContent",
        f"{t_vertex}/gemini-3-flash:generateContent",
        f"{t_vertex}/gemini-2.5-flash:generateContent"
    ]
    tum_uc_noktalar = list(dict.fromkeys(aktif_modeller + yedekler))

    istek_govdesi = {
        "contents": [{"role": "user", "parts": [{"text": prompt_metni}]}],
        "generationConfig": {"maxOutputTokens": 1500, "temperature": 0.4, "thinkingConfig": {"thinkingBudget": 0}}
    }

    son_hata = ""
    for url in tum_uc_noktalar:
