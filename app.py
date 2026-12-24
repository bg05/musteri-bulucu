import streamlit as st
import requests
import re
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from supabase import create_client, Client
from google import genai
import pandas as pd
from datetime import datetime, timedelta
import streamlit.components.v1 as components
import textwrap



try:
    SUPABASE_URL = st.secrets.get("SUPABASE_URL", "")
    SUPABASE_KEY = st.secrets.get("SUPABASE_KEY", "")
    GEMINI_API_KEY = st.secrets.get("GEMINI_API_KEY", "")
    SERPER_KEYS_RAW = st.secrets.get("SERPER_API_KEY", "")
    SERPER_KEYS = [k.strip() for k in SERPER_KEYS_RAW.split(",") if k.strip()]
    OPENROUTER_API_KEY = st.secrets.get("OPENROUTER_API_KEY", "").strip()
    GROQ_API_KEY = st.secrets.get("GROQ_API_KEY", "").strip()
    NTFY_KANAL = st.secrets.get("NTFY_KANAL", "").strip()
except Exception:
    SUPABASE_URL, SUPABASE_KEY, GEMINI_API_KEY = "", "", ""
    SERPER_KEYS, OPENROUTER_API_KEY, GROQ_API_KEY, NTFY_KANAL = [], "", "", ""

class _YerelSQLiteClient:
    def __init__(self, db_yolu="bulus_crm_yerel.db"):
        import sqlite3
        self.db_yolu = db_yolu
        conn = sqlite3.connect(self.db_yolu)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS firmalar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                place_id TEXT UNIQUE,
                firma_adi TEXT,
                kategori_basligi TEXT,
                bolge TEXT,
                il TEXT,
                ilce TEXT,
                alt_klasor TEXT,
                telefon TEXT,
                email TEXT,
                adres TEXT,
                web_sitesi TEXT,
                enlem REAL,
                boylam REAL,
                durum TEXT,
                notlar TEXT,
                olusturulma_tarihi TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()
        conn.close()

    def table(self, tablo_adi):
        return _YerelSQLiteSorgu(self.db_yolu)

class _YerelSQLiteSorgu:
    def __init__(self, db_yolu):
        self.db_yolu = db_yolu
        self._islem = "select"
        self._filtreler = []
        self._siralama = None
        self._limit_val = None
        self._veri = None

    def select(self, *args, **kwargs):
        self._islem = "select"
        return self

    def eq(self, col, val):
        self._filtreler.append(("=", col, val))
        return self

    def ilike(self, col, val):
        self._filtreler.append(("LIKE", col, val))
        return self

    def in_(self, col, vals):
        self._filtreler.append(("IN", col, list(vals)))
        return self

    @property
    def not_(self):
        return _YerelNotSarmalayici(self)

    def order(self, col, desc=False):
        self._siralama = (col, desc)
        return self

    def limit(self, n):
        self._limit_val = n
        return self

    def range(self, bas, bit):
        self._offset_val = int(bas)
        self._limit_val = int(bit) - int(bas) + 1
        return self


    def insert(self, kayitlar):
        self._islem = "insert"
        self._veri = kayitlar if isinstance(kayitlar, list) else [kayitlar]
        return self

    def upsert(self, kayitlar, on_conflict="place_id", ignore_duplicates=False):
        self._islem = "upsert"
        self._veri = kayitlar if isinstance(kayitlar, list) else [kayitlar]
        self._ignore = ignore_duplicates
        return self

    def update(self, guncel_dict):
        self._islem = "update"
        self._veri = guncel_dict
        return self

    def delete(self):
        self._islem = "delete"
        return self

    def execute(self):
        import sqlite3
        conn = sqlite3.connect(self.db_yolu)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        class _Sonuc:
            def __init__(self, d):
                self.data = d

        if self._islem == "select":
            sql = "SELECT * FROM firmalar"
            params = []
            if self._filtreler:
                kosullar = []
                for op, col, val in self._filtreler:
                    if op in ("=", "LIKE"):
                        kosullar.append(f"{col} {op} ?")
                        params.append(val)
                    elif op == "IN":
                        if not val:
                            kosullar.append("1=0")
                        else:
                            kosullar.append(f"{col} IN ({','.join(['?']*len(val))})")
                            params.extend(val)
                    elif op == "NOT IN":
                        if val:
                            kosullar.append(f"({col} IS NULL OR {col} NOT IN ({','.join(['?']*len(val))}))")
                            params.extend(val)
                sql += " WHERE " + " AND ".join(kosullar)
            if self._siralama:
                col, is_desc = self._siralama
                sql += f" ORDER BY {col} {'DESC' if is_desc else 'ASC'}"
            if self._limit_val:
                sql += f" LIMIT {int(self._limit_val)}"
            if getattr(self, "_offset_val", None):
                sql += f" OFFSET {int(self._offset_val)}"
            rows = [dict(r) for r in cur.execute(sql, params).fetchall()]

            conn.close()
            return _Sonuc(rows)

        elif self._islem in ("insert", "upsert"):
            eklenenler = []
            for item in self._veri:
                cols = [k for k in item.keys() if k != "id"]
                vals = [item[k] for k in cols]
                if self._islem == "insert" or getattr(self, "_ignore", False):
                    sql = f"INSERT OR IGNORE INTO firmalar ({','.join(cols)}) VALUES ({','.join(['?']*len(cols))})"
                else:
                    guncelle_set = ", ".join([f"{c}=excluded.{c}" for c in cols if c != "place_id"])
                    sql = f"INSERT INTO firmalar ({','.join(cols)}) VALUES ({','.join(['?']*len(cols))}) ON CONFLICT(place_id) DO UPDATE SET {guncelle_set}"
                cur.execute(sql, vals)
                eklenenler.append(item)
            conn.commit()
            conn.close()

            try:
                st.cache_data.clear()
            except Exception:
                pass

            return _Sonuc(eklenenler)

        elif self._islem == "update":
            set_parca = ", ".join([f"{k}=?" for k in self._veri.keys()])
            params = list(self._veri.values())
            sql = f"UPDATE firmalar SET {set_parca}"
            if self._filtreler:
                kosullar = []
                for op, col, val in self._filtreler:
                    kosullar.append(f"{col} {op} ?")
                    params.append(val)
                sql += " WHERE " + " AND ".join(kosullar)
            cur.execute(sql, params)
            conn.commit()
            conn.close()
            try:
                st.cache_data.clear()
            except Exception:
                pass
            return _Sonuc([self._veri])


        elif self._islem == "delete":
            sql = "DELETE FROM firmalar"
            params = []
            if self._filtreler:
                kosullar = []
                for op, col, val in self._filtreler:
                    kosullar.append(f"{col} {op} ?")
                    params.append(val)
                sql += " WHERE " + " AND ".join(kosullar)
            cur.execute(sql, params)
            conn.commit()
            conn.close()
            return _Sonuc([])

class _YerelNotSarmalayici:
    def __init__(self, sorgu):
        self.sorgu = sorgu
    def in_(self, col, vals):
        self.sorgu._filtreler.append(("NOT IN", col, list(vals)))
        return self.sorgu

class _IkizBulutSorgu:
    def __init__(self, sb_sorgu, yerel_sorgu):
        self._sb = sb_sorgu
        self._yr = yerel_sorgu
        self._yazma_mi = False

    def select(self, *args, **kwargs):
        self._sb = self._sb.select(*args, **kwargs)
        return self

    def eq(self, col, val):
        self._sb = self._sb.eq(col, val)
        self._yr = self._yr.eq(col, val)
        return self

    def ilike(self, col, val):
        self._sb = self._sb.ilike(col, val)
        self._yr = self._yr.ilike(col, val)
        return self

    def in_(self, col, vals):
        self._sb = self._sb.in_(col, vals)
        self._yr = self._yr.in_(col, vals)
        return self

    @property
    def not_(self):
        return _IkizNotSarmalayici(self)

    def order(self, col, desc=False):
        self._sb = self._sb.order(col, desc=desc)
        return self

    def limit(self, n):
        self._sb = self._sb.limit(n)
        return self

    def range(self, bas, bit):
        self._sb = self._sb.range(bas, bit)
        return self

    def insert(self, kayitlar):
        self._yazma_mi = True
        self._sb = self._sb.insert(kayitlar)
        self._yr = self._yr.insert(kayitlar)
        return self

    def upsert(self, kayitlar, on_conflict="place_id", ignore_duplicates=False):
        self._yazma_mi = True
        self._sb = self._sb.upsert(kayitlar, on_conflict=on_conflict, ignore_duplicates=ignore_duplicates)
        self._yr = self._yr.upsert(kayitlar, on_conflict=on_conflict, ignore_duplicates=ignore_duplicates)
        return self

    def update(self, guncel_dict):
        self._yazma_mi = True
        self._sb = self._sb.update(guncel_dict)
        self._yr = self._yr.update(guncel_dict)
        return self

    def delete(self):
        self._yazma_mi = True
        self._sb = self._sb.delete()
        self._yr = self._yr.delete()
        return self

    def execute(self):
        sonuc = self._sb.execute()
        if self._yazma_mi:
            try:
                self._yr.execute()
            except Exception:
                pass
            try:
                st.cache_data.clear()
            except Exception:
                pass
        return sonuc


class _IkizNotSarmalayici:
    def __init__(self, ikiz_sorgu):
        self._iq = ikiz_sorgu
    def in_(self, col, vals):
        self._iq._sb = self._iq._sb.not_.in_(col, vals)
        self._iq._yr = self._iq._yr.not_.in_(col, vals)
        return self._iq

class _IkizBulutClient:
    def __init__(self, sb_client, db_yolu="bulus_crm_yerel.db"):
        self._sb = sb_client
        self._yr = _YerelSQLiteClient(db_yolu)

    def table(self, tablo_adi):
        return _IkizBulutSorgu(self._sb.table(tablo_adi), self._yr.table(tablo_adi))

def akilli_veritabani_baglan():
    import os
    yerel_zorla = st.session_state.get("aktif_db_modu") == "YEREL" or (os.environ.get("BULUS_CRM_YEREL") == "1")
    if yerel_zorla:
        return _YerelSQLiteClient("bulus_crm_yerel.db"), "YEREL"
    if SUPABASE_URL and SUPABASE_KEY:
        sb_canli = create_client(SUPABASE_URL, SUPABASE_KEY)
        return _IkizBulutClient(sb_canli, "bulus_crm_yerel.db"), "BULUT"
    return _YerelSQLiteClient("bulus_crm_yerel.db"), "YEREL"


try:
    VARSAYILAN_GIRIS_SIFRESI = st.secrets.get("GIRIS_SIFRESI", "123456")
    VARSAYILAN_KILIT_PIN = st.secrets.get("KILIT_PIN", "2580")
    GUVENLIK_CEVABI = st.secrets.get("GUVENLIK_CEVABI", "kadir")
except Exception:
    VARSAYILAN_GIRIS_SIFRESI = "123456"
    VARSAYILAN_KILIT_PIN = "2580"
    GUVENLIK_CEVABI = "kadir"
GUVENLIK_SORUSU = "Dedenizin ismi nedir?"







st.set_page_config(page_title="Buluş Otomasyon Fiyat Teklifi", layout="wide", page_icon="🏢")

# E imza alanı
# MÜŞTERİ DİJİTAL ONAY VE EKRANDA İMZA SAYFASI (ŞİFRESİZ ERİŞİM)


onay_kodu_param = re.sub(r"[^a-zA-Z0-9_-]", "", str(st.query_params.get("onay", "")))
if onay_kodu_param:
    import json as _json_onay
    import base64 as _b64_onay
    from supabase import create_client as _sb_client_onay

    sb_musteri = _sb_client_onay(SUPABASE_URL, SUPABASE_KEY)
    res_tk_onay = sb_musteri.table("firmalar").select("*").eq("place_id", onay_kodu_param).execute()
    if not res_tk_onay.data:
        res_tk_onay = sb_musteri.table("firmalar").select("*").ilike("place_id", f"%{onay_kodu_param}%").execute()



    if not res_tk_onay.data:
        st.error("❌ Geçersiz veya süresi dolmuş teklif onay bağlantısı.")
        st.stop()

    kayit_satir = res_tk_onay.data[0]
    paket_onay = _json_onay.loads(kayit_satir.get("notlar") or "{}")
    p_sembol = (paket_onay.get("para_birimi") or "₺ TL").split()[0]

    def _p_fmt_m(s):
        return f"{float(s):,.2f} {p_sembol}".replace(",", "X").replace(".", ",").replace("X", ".")

    st.markdown(
        """
        <div style="background: linear-gradient(135deg, #0F172A 0%, #1E293B 100%); padding: 18px 22px; border-radius: 10px; border-bottom: 3px solid #00E5FF; margin-bottom: 16px;">
            <div style="font-size: 22px; font-weight: 800; color: #FFFFFF;">BULUŞ OTOMASYON</div>
            <div style="font-size: 11px; color: #00E5FF; font-weight: 700;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</div>
            <div style="font-size: 13px; color: #E2E8F0; margin-top: 6px;">📑 <b>Dijital Fiyat Teklifi İnceleme & Onay Formu</b></div>
        </div>
        """,
        unsafe_allow_html=True
    )

    with st.container(border=True):
        st.markdown(f"### 🏢 {paket_onay.get('firma_adi', '')}")
        st.caption(f"📍 {paket_onay.get('adres', '')}  |  🔢 Teklif No: **{paket_onay.get('teklif_no', '')}**  |  📅 Tarih: **{paket_onay.get('tarih', '')}**")
        st.markdown(f"**Sayın {paket_onay.get('yetkili', 'Yetkili')},**")
        if paket_onay.get("sunus_metni"):
            st.write(paket_onay.get("sunus_metni"))

        st.divider()
        st.markdown("**📋 Teklif Kalemleri & Fiyatlandırma:**")
        kalem_listesi_m = paket_onay.get("kalemler") or []
        ara_t_m = sum(float(k.get("Tutar", 0)) for k in kalem_listesi_m)
        isk_m = float(paket_onay.get("iskonto", 0))
        kdv_o_m = int(paket_onay.get("kdv_orani", 20))
        isk_sonrasi_m = max(0.0, ara_t_m - isk_m)
        kdv_t_m = round(isk_sonrasi_m * (kdv_o_m / 100.0), 2)
        genel_t_m = round(isk_sonrasi_m + kdv_t_m, 2)

        for i_m, km in enumerate(kalem_listesi_m, 1):
            st.markdown(f"**{i_m}.** {km.get('Hizmet / Malzeme Açıklaması')} — `{km.get('Miktar'):g} {km.get('Birim')}` × `{_p_fmt_m(km.get('Birim Fiyat', 0))}` = **{_p_fmt_m(km.get('Tutar', 0))}**")

        st.divider()
        st.markdown(f"• **Ara Toplam:** {_p_fmt_m(ara_t_m)}")
        if isk_m > 0:
            st.markdown(f"• **İskonto:** -{_p_fmt_m(isk_m)}")
        st.markdown(f"• **KDV (%{kdv_o_m}):** {_p_fmt_m(kdv_t_m)}")
        st.markdown(f"#### 💰 GENEL TOPLAM: {_p_fmt_m(genel_t_m)}")

        if paket_onay.get("ticari_sartlar"):
            st.info(f"**📜 Ticari Şartlar & Garanti Koşulları:**\n\n{paket_onay.get('ticari_sartlar')}")

    if paket_onay.get("dijital_onay_durumu") == "ONAYLANDI":
        st.success(f"✅ Bu teklif **{paket_onay.get('dijital_onay_tarihi')}** tarihinde **{paket_onay.get('dijital_onaylayan')}** tarafından dijital olarak onaylanmıştır.")
        if paket_onay.get("dijital_imza_b64"):
            st.markdown(
                f'<div style="margin-top: 10px;">'
                f'<div style="background: #FFFFFF; border: 2px solid #0284C7; border-radius: 10px; padding: 24px; min-height: 220px; display: flex; align-items: center; justify-content: center; max-width: 480px;">'
                f'<img src="{paket_onay["dijital_imza_b64"]}" style="width: 100%; max-height: 210px; object-fit: contain; display: block;" />'
                f'</div>'
                f'<div style="color: #94A3B8; font-size: 12.5px; font-weight: 700; margin-top: 6px;">✍️ Müşteri Dijital İmzası</div>'
                f'</div>',
                unsafe_allow_html=True
            )



        st.stop()

    st.subheader("✍️ Dijital İmza & Teklif Onayı")
    onaylayan_ad_inp = st.text_input("👤 Adınız Soyadınız & Ünvanınız*:", value=paket_onay.get("onaylayan_kisi") or paket_onay.get("yetkili", ""))

 
    onay_zaman_m = (datetime.utcnow() + timedelta(hours=3)).strftime("%d.%m.%Y %H:%M")
    paket_json_js = _json_onay.dumps(paket_onay, ensure_ascii=False)
    ntfy_url_js = ("https://ntfy." + f"sh/{NTFY_KANAL}") if NTFY_KANAL else ""

    imza_tam_bilesen = f"""
    <div style="font-family: 'Segoe UI', sans-serif; color: #E2E8F0;">
        <div style="font-size: 14px; font-weight: 700; margin-bottom: 6px;">🖊️ 1. Adım: Aşağıdaki Beyaz Alana Parmağınızla veya Farenizle İmzanızı Çizin:</div>
        <canvas id="imzaPad" width="520" height="230" style="background: #FFFFFF; border: 2px dashed #0284C7; border-radius: 8px; touch-action: none; cursor: crosshair; width: 100%; max-width: 420px; height: 155px; display: block;"></canvas>


        <div style="margin-top: 10px; display: flex; gap: 10px; flex-wrap: wrap;">
            <button type="button" onclick="temizleImza()" style="background: #475569; color: white; border: none; padding: 9px 14px; border-radius: 6px; cursor: pointer; font-weight: 600;">🗑️ İmzayı Sıfırla &amp; Yeniden Çiz</button>
            <button type="button" onclick="imzayiMuhurle()" id="btnImzaAl" style="background: #0284C7; color: white; border: none; padding: 9px 16px; border-radius: 6px; cursor: pointer; font-weight: 700;">🔒 2. Adım: İmzayı Mühürle &amp; Kilitle</button>
        </div>

        <div id="imzaDurum" style="font-size: 13.5px; color: #38BDF8; margin-top: 8px; font-weight: 600; line-height: 1.4;"></div>

        <div id="sadeImzaKutu" style="display: none; background: rgba(234, 179, 8, 0.16); border: 1px solid #EAB308; padding: 10px 12px; border-radius: 6px; margin-top: 10px; color: #FEF08A; font-size: 13px;">
            <label style="cursor: pointer; display: flex; align-items: center; gap: 8px; font-weight: 600;">
                <input type="checkbox" id="chkSadeOnay" style="width: 18px; height: 18px; cursor: pointer;" />
                <span>⚠️ Çiziminiz tek hat / sade görünüyor. Bu çizimin şahsıma ait resmi imza olduğunu kabul ediyorum.</span>
            </label>
        </div>

        <button type="button" id="btnOnaylaGonder" onclick="teklifiOnaylaGonder()" disabled style="
            margin-top: 14px; width: 100%; padding: 12px; border: none; border-radius: 8px;
            background: #334155; color: #94A3B8; font-size: 15px; font-weight: 800; cursor: not-allowed;
        ">✅ 3. Adım: Teklifi Dijital Olarak Onaylıyorum</button>
    </div>

    <script>
    const SB_URL = {SUPABASE_URL!r};
    const SB_KEY = {SUPABASE_KEY!r};
    const KAYIT_ID = {kayit_satir["id"]!r};
    const ESKI_ADRES = {str(kayit_satir.get("adres", ""))!r};
    const ONAY_ZAMAN = {onay_zaman_m!r};
    const ONAYLAYAN_AD = {onaylayan_ad_inp.strip()!r};
    const PAKET_OBJ = JSON.parse({paket_json_js!r});
    const GENEL_TUTAR_STR = {_p_fmt_m(genel_t_m)!r};
    const NTFY_URL = {ntfy_url_js!r};

    const canvas = document.getElementById('imzaPad');
    const ctx = canvas.getContext('2d');
    ctx.strokeStyle = '#0F172A';
    ctx.lineWidth = 2.6;
    ctx.lineCap = 'round';

    let ciziyor = false;
    let muhurlendi = false;
    let duzVeyaBasitMi = false;
    let minX = 9999, maxX = -1, minY = 9999, maxY = -1;
    let toplamYol = 0;
    let sonX = null, sonY = null, oncekiAci = null;
    let yonDegisimSayisi = 0;

    function posAl(e) {{
        const rect = canvas.getBoundingClientRect();
        const clientX = e.touches ? e.touches[0].clientX : e.clientX;
        const clientY = e.touches ? e.touches[0].clientY : e.clientY;
        return {{ x: (clientX - rect.left) * (canvas.width / rect.width), y: (clientY - rect.top) * (canvas.height / rect.height) }};
    }}

    function noktaKaydet(p, yeniBaslangic) {{
        if (p.x < minX) minX = p.x;
        if (p.x > maxX) maxX = p.x;
        if (p.y < minY) minY = p.y;
        if (p.y > maxY) maxY = p.y;
        if (!yeniBaslangic && sonX !== null) {{
            const dx = p.x - sonX;
            const dy = p.y - sonY;
            const mesafe = Math.hypot(dx, dy);
            if (mesafe > 3) {{
                toplamYol += mesafe;
                const aci = Math.atan2(dy, dx);
                if (oncekiAci !== null) {{
                    let fark = Math.abs(aci - oncekiAci);
                    if (fark > Math.PI) fark = 2 * Math.PI - fark;
                    if (fark > 0.65) yonDegisimSayisi++;
                }}
                oncekiAci = aci;
            }}
        }} else {{
            oncekiAci = null;
        }}
        sonX = p.x;
        sonY = p.y;
    }}


    canvas.addEventListener('mousedown', (e) => {{
        if (muhurlendi) return;
        ciziyor = true;
        const p = posAl(e);
        noktaKaydet(p, true);
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
    }});
    canvas.addEventListener('mousemove', (e) => {{
        if (!ciziyor || muhurlendi) return;
        const p = posAl(e);
        noktaKaydet(p, false);
        ctx.lineTo(p.x, p.y);
        ctx.stroke();
    }});
    canvas.addEventListener('mouseup', () => {{ ciziyor = false; }});

    canvas.addEventListener('touchstart', (e) => {{
        e.preventDefault();
        if (muhurlendi) return;
        ciziyor = true;
        const p = posAl(e);
        noktaKaydet(p, true);
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
    }});
    canvas.addEventListener('touchmove', (e) => {{
        e.preventDefault();
        if (!ciziyor || muhurlendi) return;
        const p = posAl(e);
        noktaKaydet(p, false);
        ctx.lineTo(p.x, p.y);
        ctx.stroke();
    }});
    canvas.addEventListener('touchend', () => {{ ciziyor = false; }});

    function onayButonDurum(aktif) {{
        const b = document.getElementById('btnOnaylaGonder');
        b.disabled = !aktif;
        b.style.background = aktif ? '#EF4444' : '#334155';
        b.style.color = aktif ? '#FFFFFF' : '#94A3B8';
        b.style.cursor = aktif ? 'pointer' : 'not-allowed';
    }}

    function temizleImza() {{
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ciziyor = false;
        muhurlendi = false;
        duzVeyaBasitMi = false;
        minX = 9999; maxX = -1; minY = 9999; maxY = -1;
        toplamYol = 0; sonX = null; sonY = null; oncekiAci = null; yonDegisimSayisi = 0;
        canvas.style.border = '2px dashed #0284C7';
        canvas.style.background = '#FFFFFF';
        canvas.style.cursor = 'crosshair';
        const btn = document.getElementById('btnImzaAl');
        btn.disabled = false;
        btn.style.background = '#0284C7';
        btn.innerText = '🔒 2. Adım: İmzayı Mühürle & Kilitle';
        document.getElementById('sadeImzaKutu').style.display = 'none';
        document.getElementById('chkSadeOnay').checked = false;
        onayButonDurum(false);
        document.getElementById('imzaDurum').style.color = '#FACC15';
        document.getElementById('imzaDurum').innerText = '🗑️ İmza alanı temizlendi. Onay butonu devre dışı bırakıldı.';
    }}

    function imzayiMuhurle() {{
        const genislik = maxX - minX;
        const yukseklik = maxY - minY;
        if (maxX < 0 || toplamYol < 115 || (genislik < 65 && yukseklik < 35) || yonDegisimSayisi < 2) {{
            document.getElementById('imzaDurum').style.color = '#F87171';
            document.getElementById('imzaDurum').innerText = '⛔ Geçersiz imza! Nokta, kısa çizgi veya kıvrımsız düz çizgiler kabul edilmez. Lütfen gerçek imzanızı çizin.';
            return;
        }}
        duzVeyaBasitMi = (yonDegisimSayisi < 5 || yukseklik < 22 || genislik < 45);

        
        muhurlendi = true;
        canvas.style.border = duzVeyaBasitMi ? '2px solid #EAB308' : '2px solid #16A34A';
        canvas.style.background = duzVeyaBasitMi ? '#FEFCE8' : '#F0FDF4';
        canvas.style.cursor = 'not-allowed';
        const btn = document.getElementById('btnImzaAl');
        btn.disabled = true;
        btn.style.background = '#16A34A';
        btn.innerText = '✅ İmza Mühürlendi (Kilitli)';
        onayButonDurum(true);

        if (duzVeyaBasitMi) {{
            document.getElementById('sadeImzaKutu').style.display = 'block';
            document.getElementById('imzaDurum').style.color = '#FACC15';
            document.getElementById('imzaDurum').innerText = '⚠️ Çiziminiz tek hatlı / sade görünüyor. Lütfen aşağıdaki onay kutusunu işaretleyip Onayla butonuna basın.';
        }} else {{
            document.getElementById('sadeImzaKutu').style.display = 'none';
            document.getElementById('imzaDurum').style.color = '#4ADE80';
            document.getElementById('imzaDurum').innerText = '🔒 İmzanız mühürlendi ve kilitlendi! Şimdi aşağıdaki kırmızı Onayla butonuna basabilirsiniz.';
        }}
    }}

    async function teklifiOnaylaGonder() {{
        if (!muhurlendi) {{
            alert('Lütfen önce imzanızı çizip Mühürle butonuna basın.');
            return;
        }}
        if (!ONAYLAYAN_AD || ONAYLAYAN_AD.trim().length < 2) {{
            alert('Lütfen üstteki kutuya Adınızı Soyadınızı ve Ünvanınızı yazın.');
            return;
        }}
        if (duzVeyaBasitMi && !document.getElementById('chkSadeOnay').checked) {{
            alert('Lütfen sarı kutudaki "Bu çizimin şahsıma ait resmi imza olduğunu kabul ediyorum" onay kutusunu işaretleyin.');
            return;
        }}
        const btnGonder = document.getElementById('btnOnaylaGonder');
        btnGonder.disabled = true;
        btnGonder.innerText = '⏳ Dijital Onay Kaydediliyor...';

        PAKET_OBJ.dijital_onay_durumu = 'ONAYLANDI';
        PAKET_OBJ.dijital_onay_tarihi = ONAY_ZAMAN;
        PAKET_OBJ.dijital_onaylayan = ONAYLAYAN_AD.trim();
        PAKET_OBJ.dijital_imza_b64 = canvas.toDataURL('image/png');

        const yeniAdres = ('✅ ONAYLANDI (' + ONAY_ZAMAN + ') | ' + ESKI_ADRES).substring(0, 180);

        try {{
            const resp = await fetch(SB_URL + '/rest/v1/firmalar?id=eq.' + KAYIT_ID, {{
                method: 'PATCH',
                headers: {{
                    'apikey': SB_KEY,
                    'Authorization': 'Bearer ' + SB_KEY,
                    'Content-Type': 'application/json',
                    'Prefer': 'return=minimal'
                }},
                body: JSON.stringify({{
                    adres: yeniAdres,
                    notlar: JSON.stringify(PAKET_OBJ)
                }})
            }});
            if (resp.ok) {{
                if (NTFY_URL) {{
                    try {{
                        await fetch(NTFY_URL, {{
                            method: 'POST',
                            body: '✅ TEKLİF ONAYLANDI: ' + (PAKET_OBJ.firma_adi || '') + ' (' + ONAYLAYAN_AD.trim() + ') - Tutar: ' + GENEL_TUTAR_STR
                        }});
                    }} catch (e) {{}}
                }}
                document.getElementById('imzaDurum').style.color = '#4ADE80';
                document.getElementById('imzaDurum').innerText = '🎉 Teklif başarıyla onaylandı! Sayfa yenileniyor...';
                setTimeout(() => {{ window.parent.location.reload(); }}, 900);
            }} else {{
                btnGonder.disabled = false;
                btnGonder.innerText = '✅ 3. Adım: Teklifi Dijital Olarak Onaylıyorum';
                alert('Kayıt sırasında bağlantı hatası oluştu, lütfen tekrar deneyin.');
            }}
        }} catch (err) {{
            btnGonder.disabled = false;
            btnGonder.innerText = '✅ 3. Adım: Teklifi Dijital Olarak Onaylıyorum';
            alert('Bağlantı hatası: ' + err);
        }}
    }}
    </script>
    """
    components.html(imza_tam_bilesen, height=510)

    st.stop()

import hashlib as _hl_oturum
import base64 as _b64_giris
import os as _os_giris


def _buluttan_guvenlik_oku():
    try:
        sb_g, _ = akilli_veritabani_baglan()
        res_g = sb_g.table("firmalar").select("notlar").eq("place_id", "sabit_guvenlik_ayarlari").execute()
        if res_g.data and res_g.data[0].get("notlar"):
            parcalar = str(res_g.data[0]["notlar"]).split("|")
            if len(parcalar) == 2 and parcalar[0].strip() and parcalar[1].strip():
                return parcalar[0].strip(), parcalar[1].strip()
    except Exception:
        pass
    return str(VARSAYILAN_GIRIS_SIFRESI), str(VARSAYILAN_KILIT_PIN)



GIRIS_SIFRESI, KILIT_PIN = _buluttan_guvenlik_oku()

_oturum_token = _hl_oturum.sha256(f"bulus_oturum_{GIRIS_SIFRESI}".encode()).hexdigest()[:16]
_kilit_token = _hl_oturum.sha256(f"bulus_kilit_{KILIT_PIN}".encode()).hexdigest()[:16]

if "giris_yapildi" not in st.session_state:
    st.session_state["giris_yapildi"] = (st.query_params.get("oturum") == _oturum_token)
if "ekran_kilitli" not in st.session_state:
    st.session_state["ekran_kilitli"] = (st.query_params.get("kilit") == _kilit_token)

if not st.session_state["giris_yapildi"]:
    components.html(
        f"""
        <script>
        try {{
            const sTok = window.parent.sessionStorage.getItem('crm_oturum_aktif');
            if (sTok === {_oturum_token!r}) {{
                const u = new URL(window.parent.location.href);
                if (u.searchParams.get('oturum') !== {_oturum_token!r}) {{
                    u.searchParams.set('oturum', {_oturum_token!r});
                    window.parent.location.replace(u.toString());
                }}
            }}
        }} catch (e) {{}}
        </script>
        """,
        height=0
    )

    giris_logo_html = ""
    if _os_giris.path.exists("logo.png"):
        with open("logo.png", "rb") as _glf:
            _gb64 = _b64_giris.b64encode(_glf.read()).decode("utf-8")
        giris_logo_html = f'<img src="data:image/png;base64,{_gb64}" style="width: 76px; height: 76px; border-radius: 50%; background: #F8FAFC; padding: 5px; border: 2px solid #38BDF8; box-shadow: 0 4px 16px rgba(15, 23, 42, 0.45); object-fit: contain; margin: 0 auto 14px auto; display: block;" />'
    else:
        giris_logo_html = '<div style="font-size: 44px; margin-bottom: 10px;">🏢</div>'

 
    st.markdown(
        """
        <style>
        [data-testid="stAppViewContainer"],
        [data-testid="stHeader"],
        .stApp {
            background-color: #1E222A !important;
        }
        div[data-testid="stColumn"]:has(.kurumsal-dis-kutu) {
            background: #0A1320 !important;
            border: 1.5px solid #2B4568 !important;
            border-radius: 16px !important;
            padding: 32px 34px 40px 34px !important;
            box-shadow: 0 18px 45px rgba(0, 0, 0, 0.45) !important;
        }
        div[data-testid="stForm"] {
            background-color: #0B1624 !important;
            border: 1.5px solid #3A5D8A !important;
            border-radius: 12px !important;
            padding: 20px 22px !important;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35) !important;
        }
        div[data-testid="stForm"] input {
            background-color: #132238 !important;
            border: 1px solid #41689A !important;
            color: #F8FAFC !important;
        }
        div[data-testid="stForm"] button[kind="primaryFormSubmit"],
        div[data-testid="stFormSubmitButton"] button {
            background: #132238 !important;
            border: 1.5px solid #4B74A6 !important;
            color: #F8FAFC !important;
            font-weight: 700 !important;
            border-radius: 8px !important;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35) !important;
            transition: all 0.2s ease !important;
        }
        div[data-testid="stForm"] button[kind="primaryFormSubmit"]:hover,
        div[data-testid="stFormSubmitButton"] button:hover {
            background: #1B2F4B !important;
            border-color: #7DD3FC !important;
        }
        div[data-testid="stExpander"] {
            background-color: #0B1624 !important;
            border: 1.5px solid #3A5D8A !important;
            border-radius: 10px !important;
            box-shadow: 0 4px 14px rgba(0, 0, 0, 0.3) !important;
        }
        </style>
        """,
        unsafe_allow_html=True
    )

    st.markdown("<div style='height: 22px;'></div>", unsafe_allow_html=True)
    _, dis_cerceve_col, _ = st.columns((0.75, 2.5, 0.75))
    with dis_cerceve_col:
        st.markdown(
            f"""
            <div class="kurumsal-dis-kutu" style="text-align: center; padding: 8px 16px 24px 16px;">
                {giris_logo_html}
                <div style="font-size: 30px; font-weight: 800; color: #F8FAFC; letter-spacing: 1.2px; line-height: 1.2;">BULUŞ OTOMASYON</div>
                <div style="font-size: 16.5px; font-weight: 700; color: #7DD3FC; letter-spacing: 6.5px; margin-top: 10px;">AKILLI İŞ PLATFORMU</div>
            </div>
            """,
            unsafe_allow_html=True
        )

        _, ic_form_col, _ = st.columns((0.9, 1.4, 0.9))
        with ic_form_col:
            with st.form("crm_kurumsal_giris_form", border=True):
                sifre = st.text_input("🔑 Uygulama Şifresi:", type="password", placeholder="Şifrenizi girin...")
                giris_gonder = st.form_submit_button("Giriş Yap", type="primary", use_container_width=True)
                if giris_gonder:
                    if sifre == GIRIS_SIFRESI:
                        st.session_state["giris_yapildi"] = True
                        st.session_state["ekran_kilitli"] = False
                        st.query_params["oturum"] = _oturum_token
                        components.html(f"<script>try{{window.parent.sessionStorage.setItem('crm_oturum_aktif', {_oturum_token!r});}}catch(e){{}}</script>", height=0)
                        st.rerun()
                    else:
                        st.error("❌ Hatalı şifre!")



            with st.expander("🛠️ Giriş Şifresi Oluştur / Sıfırla", expanded=False):
                st.caption(f"❓ **Güvenlik Sorusu:** {GUVENLIK_SORUSU}")
                with st.form("crm_sifre_yenile_form", border=False):
                    soru_cevap_inp = st.text_input("Güvenlik Cevabınız:", type="password", placeholder="Cevabınızı yazın...")
                    yeni_sifre_inp = st.text_input("Yeni Giriş Şifreniz:", type="password", placeholder="En az 4 karakter")
                    kaydet_guv_btn = st.form_submit_button("💾 Yeni Giriş Şifresini Kaydet", use_container_width=True)
                    if kaydet_guv_btn:
                        if soru_cevap_inp.strip().lower() != str(GUVENLIK_CEVABI).strip().lower():
                            st.error("❌ Güvenlik sorusu cevabı hatalı!")
                        elif len(yeni_sifre_inp.strip()) < 4:
                            st.warning("⚠️ Giriş şifresi en az 4 karakter olmalıdır.")
                        else:
                            sb_g_kayit = create_client(SUPABASE_URL, SUPABASE_KEY)
                            veri_guv = {
                                "place_id": "sabit_guvenlik_ayarlari",
                                "firma_adi": "SABİT - GÜVENLİK AYARLARI",
                                "kategori_basligi": "Sabit",
                                "bolge": "Sabit",
                                "il": "Sabit",
                                "ilce": "Sabit",
                                "alt_klasor": "Sabit",
                                "telefon": "Yok",
                                "email": "Yok",
                                "adres": "Sabit",
                                "web_sitesi": "",
                                "enlem": None,
                                "boylam": None,
                                "durum": "SabitKonum",
                                "notlar": f"{yeni_sifre_inp.strip()}|{KILIT_PIN}"
                            }
                            sb_g_kayit.table("firmalar").upsert([veri_guv], on_conflict="place_id").execute()
                            st.success("✅ Yeni giriş şifreniz buluta kaydedildi! Yukarıdan giriş yapabilirsiniz.")
    st.stop()





            

if st.session_state.get("ekran_kilitli"):
    st.markdown(
        """
        <style>
        [data-testid="stAppViewContainer"],
        [data-testid="stHeader"],
        .stApp {
            background-color: #1E222A !important;
        }
        div[data-testid="stColumn"]:has(.kurumsal-kilit-kutu) {
            background: #0A1320 !important;
            border: 1.5px solid #2B4568 !important;
            border-radius: 16px !important;
            padding: 32px 34px 40px 34px !important;
            box-shadow: 0 18px 45px rgba(0, 0, 0, 0.45) !important;
        }
        div[data-testid="stForm"] {
            background-color: #0B1624 !important;
            border: 1.5px solid #3A5D8A !important;
            border-radius: 12px !important;
            padding: 20px 22px !important;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35) !important;
        }
        div[data-testid="stForm"] input {
            background-color: #132238 !important;
            border: 1px solid #41689A !important;
            color: #F8FAFC !important;
            text-align: center !important;
            font-size: 18px !important;
            letter-spacing: 6px !important;
        }
        div[data-testid="stForm"] button[kind="primaryFormSubmit"],
        div[data-testid="stFormSubmitButton"] button {
            background: #132238 !important;
            border: 1.5px solid #4B74A6 !important;
            color: #F8FAFC !important;
            font-weight: 700 !important;
            border-radius: 8px !important;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35) !important;
            transition: all 0.2s ease !important;
        }
        div[data-testid="stForm"] button[kind="primaryFormSubmit"]:hover,
        div[data-testid="stFormSubmitButton"] button:hover {
            background: #1B2F4B !important;
            border-color: #7DD3FC !important;
        }
        </style>
        """,
        unsafe_allow_html=True
    )

    st.markdown("<div style='height: 36px;'></div>", unsafe_allow_html=True)
    _, kilit_dis_col, _ = st.columns((1.15, 1.7, 1.15))
    with kilit_dis_col:
        st.markdown(
            """
            <div class="kurumsal-kilit-kutu" style="text-align: center; padding: 6px 16px 20px 16px;">
                <div style="font-size: 40px; margin-bottom: 6px;">🔐</div>
                <div style="font-size: 24px; font-weight: 800; color: #F8FAFC; letter-spacing: 1.2px;">EKRAN KİLİTLENDİ</div>
                <div style="font-size: 12.5px; color: #7DD3FC; margin-top: 6px;">Devam etmek için 4 haneli PIN kodunuzu girin</div>
            </div>
            """,
            unsafe_allow_html=True
        )

        _, kilit_ic_col, _ = st.columns((0.5, 1.8, 0.5))
        with kilit_ic_col:
            
            
            if "pin_kilit_hata_sayaci" not in st.session_state:
                st.session_state["pin_kilit_hata_sayaci"] = 0

            with st.form("crm_kilit_pin_form", border=True):
                girilen_pin = st.text_input("🔢 4 Haneli PIN Kodu:", type="password", max_chars=4, placeholder="••••")
                pin_gonder = st.form_submit_button("Kilidi Aç", type="primary", use_container_width=True)
                if pin_gonder:
                    if girilen_pin == str(KILIT_PIN):
                        st.session_state["pin_kilit_hata_sayaci"] = 0
                        st.session_state["ekran_kilitli"] = False
                        if "kilit" in st.query_params:
                            del st.query_params["kilit"]
                        components.html("<script>try{window.parent.sessionStorage.removeItem('crm_ekran_kilitli');}catch(e){}</script>", height=0)
                        st.rerun()
                    else:
                        st.session_state["pin_kilit_hata_sayaci"] += 1
                        kalan_hak = 5 - st.session_state["pin_kilit_hata_sayaci"]
                        if kalan_hak <= 0:
                            st.session_state["pin_kilit_hata_sayaci"] = 0
                            st.session_state["giris_yapildi"] = False
                            st.session_state["ekran_kilitli"] = False
                            for _sil_qp in ("oturum", "kilit", "aktif_ekran", "secili_il", "secili_ilce", "secili_alt_klasor"):
                                if _sil_qp in st.query_params:
                                    del st.query_params[_sil_qp]
                            components.html("<script>try{window.parent.sessionStorage.removeItem('crm_oturum_aktif'); window.parent.sessionStorage.removeItem('crm_ekran_kilitli');}catch(e){}</script>", height=0)
                            st.rerun()
                        else:
                            st.error(f"❌ Hatalı PIN kodu! Kalan deneme hakkınız: {kalan_hak}")
            
            

    st.stop()



# Tarayıcı sekmesi açık kaldığı sürece oturumu koru + 30 dakika hareketsizlikte PIN kilidine geç
components.html(
    f"""
    <script>
    (function() {{
        const ust = window.parent;
        try {{
            ust.sessionStorage.setItem('crm_oturum_aktif', {_oturum_token!r});
            if (ust.sessionStorage.getItem('crm_ekran_kilitli') === '1') {{
                const uK = new URL(ust.location.href);
                if (uK.searchParams.get('kilit') !== {_kilit_token!r}) {{
                    uK.searchParams.set('kilit', {_kilit_token!r});
                    ust.location.replace(uK.toString());
                }}
            }}
        }} catch (e) {{}}

        const SURE_MS = 30 * 60 * 1000;
        function ekranKilitle() {{
            try {{
                ust.sessionStorage.setItem('crm_ekran_kilitli', '1');
                const u = new URL(ust.location.href);
                u.searchParams.set('oturum', {_oturum_token!r});
                u.searchParams.set('kilit', {_kilit_token!r});
                ust.location.replace(u.toString());
            }} catch (e) {{}}
        }}
        function sayacSifirla() {{
            if (ust.__crmIdleTimer) ust.clearTimeout(ust.__crmIdleTimer);
            ust.__crmIdleTimer = ust.setTimeout(ekranKilitle, SURE_MS);
        }}
        if (!ust.__crmIdleDinleyiciVar) {{
            ust.__crmIdleDinleyiciVar = true;
            ['mousemove', 'mousedown', 'keydown', 'touchstart', 'scroll'].forEach(ev => {{
                ust.document.addEventListener(ev, sayacSifirla, true);
            }});
        }}
        sayacSifirla();
    }})();
    </script>
    """,
    height=0
)


@st.cache_resource
def init_ai_client():
    if GEMINI_API_KEY:
        return genai.Client(api_key=GEMINI_API_KEY, vertexai=True)
    return None

try:
    supabase, AKTIF_DB_MODU = akilli_veritabani_baglan()
    gemini_client = init_ai_client()
except Exception as _baglanti_hata:
    st.error(f"⚠️ Bulut (Supabase) bağlantısı kurulamadı! Karışıklık olmaması için sistem otomatik yerel moda geçmedi. İnternetinizi kontrol edin veya sol menüden Yerel Modu açın.\n\nDetay: {_baglanti_hata}")
    st.stop()


# 2. PARÇA


def gemini_ile_yanit_uret(prompt_metni):
    anahtar = GEMINI_API_KEY.strip().replace('"', '').replace("'", "")
    basliklar = {"Content-Type": "application/json", "x-goog-api-key": anahtar}
    t_gemini = "https://generativelanguage.googleapis." + "com/v1beta/models"

    uc_noktalar = [
        f"{t_gemini}/gemini-3.8-flash:generateContent",
        f"{t_gemini}/gemini-2.5-flash:generateContent",
        f"{t_gemini}/gemini-3-flash:generateContent",
        f"{t_gemini}/gemini-2.5-pro:generateContent"
    ]

    istek_govdesi = {
        "contents": [{"role": "user", "parts": [{"text": prompt_metni}]}],
        "generationConfig": {"maxOutputTokens": 2500, "temperature": 0.4}
    }

    son_hata = ""
    for url in uc_noktalar:
        try:
            resp = requests.post(url, headers=basliklar, json=istek_govdesi, timeout=25)
            if resp.status_code == 200:
                data = resp.json()
                adaylar = data.get("candidates", [])
                if adaylar:
                    parcalar = adaylar[0].get("content", {}).get("parts", [])
                    tam_yazi = "".join([p.get("text", "") for p in parcalar]).strip()
                    if len(tam_yazi) > 10:
                        return True, tam_yazi
            elif resp.status_code == 429:
                return False, "⏳ Ücretsiz Gemini kotanız doldu. 1 dakika bekleyin veya OpenRouter modellerini seçin."
            else:
                if not son_hata:
                    son_hata = f"Kod {resp.status_code} ({url.split('/')[-1]}): {resp.text[:160]}"
        except Exception as e:
            if not son_hata:
                son_hata = str(e)[:160]
    return False, son_hata


def coklu_ai_yanit_uret(prompt_metni, secilen_model="Google Gemini (Ücretsiz - Mevcut Anahtar)"):
    if "Gemini" in secilen_model:
        return gemini_ile_yanit_uret(prompt_metni)


    if "Groq" in secilen_model:
        if not GROQ_API_KEY:
            return False, "Groq için Streamlit Secrets bölümüne ücretsiz 'GROQ_API_KEY' eklemelisiniz."
        
        groq_headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
        groq_base = "https://api.groq." + "com/openai/v1"
        
        # Hesabınızda o an aktif olan sohbet modellerini otomatik çek
        aktif_groq_modelleri = []
        try:
            m_resp = requests.get(f"{groq_base}/models", headers=groq_headers, timeout=10)
            if m_resp.status_code == 200:
                for m in m_resp.json().get("data", []):
                    m_id = m.get("id", "")
                    if m_id and not any(x in m_id.lower() for x in ["whisper", "guard", "tts", "embed", "vision", "orpheus", "arabic", "canopylabs", "playai"]):

                        aktif_groq_modelleri.append(m_id)
        except Exception:
            pass

        # En güçlü modelleri önceliklendir
    #    oncelikli = [m for m in aktif_groq_modelleri if "70b" in m or "gpt" in m or "qwen" in m or "llama" in m]
    #    digerleri = [m for m in aktif_groq_modelleri if m not in oncelikli]
    #    denenecek_groq = list(dict.fromkeys(oncelikli + digerleri + ["llama-3.3-70b-versatile"]))
        oncelikli = [m for m in aktif_groq_modelleri if any(k in m.lower() for k in ["70b", "120b", "32b", "compound", "llama-4", "qwen", "gpt"])]
        digerleri = [m for m in aktif_groq_modelleri if m not in oncelikli]
        denenecek_groq = list(dict.fromkeys(oncelikli + digerleri))



        son_groq_hata = ""
        for g_mod in denenecek_groq:
            try:
                resp = requests.post(
                    f"{groq_base}/chat/completions",
                    headers=groq_headers,
                    json={
                        "model": g_mod,
                        "messages": [{"role": "user", "content": prompt_metni}],
                        "temperature": 0.3
                    },
                    timeout=25
                )
                if resp.status_code == 200:
                    icerik = resp.json().get("choices", [{}])[0].get("message", {}).get("content", "")
                    if icerik and icerik.strip():
                        return True, icerik.strip()
                else:
                    son_groq_hata = f"Groq Hata ({resp.status_code} - {g_mod}): {resp.text[:140]}"
            except Exception as e:
                son_groq_hata = str(e)[:140]
        return False, son_groq_hata
    





    if not OPENROUTER_API_KEY:
        return False, "Bu model için Streamlit Secrets bölümüne ücretsiz 'OPENROUTER_API_KEY' eklemelisiniz."


    model_haritasi = {
        "ChatGPT / OpenAI GPT-OSS (Ücretsiz - OpenRouter)": ["openai/gpt-oss-120b:free", "openai/gpt-oss-20b:free", "openrouter/free"],
        "Mistral AI Small 3.1 (Ücretsiz - OpenRouter)": ["mistralai/mistral-small-3.1-24b-instruct:free", "openrouter/free"],
        "Google Gemma 3 27B (Ücretsiz - OpenRouter)": ["google/gemma-3-27b-it:free", "openrouter/free"],
        "DeepSeek (Ücretsiz - OpenRouter)": ["deepseek/deepseek-r1-0528:free", "deepseek/deepseek-r1:free", "openrouter/free"],
        "Meta Llama 3.3 70B (Ücretsiz - OpenRouter)": ["meta-llama/llama-3.3-70b-instruct:free", "openrouter/free"],
        "Qwen 2.5 72B (Ücretsiz - OpenRouter)": ["qwen/qwen3-32b:free", "qwen/qwen-2.5-72b-instruct:free", "openrouter/free"],
        "Kimi / Moonshot (Ücretsiz - OpenRouter)": ["openrouter/free", "google/gemma-3-27b-it:free"]
    }





    denenecek_modeller = model_haritasi.get(secilen_model, ["openrouter/free"])

    son_hata = ""
    or_url = "https://openrouter." + "ai/api/v1/chat/completions"
    for or_model_kodu in denenecek_modeller:
        try:
            resp = requests.post(
                or_url,
                headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"},
                json={"model": or_model_kodu, "messages": [{"role": "user", "content": prompt_metni}], "temperature": 0.3},
                timeout=35
            )
            if resp.status_code == 200:
                icerik = resp.json().get("choices", [{}])[0].get("message", {}).get("content", "")
                if icerik and icerik.strip():
                    return True, icerik.strip()
            else:
                son_hata = f"OpenRouter Hata ({resp.status_code}): {resp.text[:140]}"
        except Exception as e:
            son_hata = str(e)[:140]
    return False, son_hata



# 3. PARÇA
def ascii_normalize(metin):
    if not metin:
        return ""
    degisim = {"İ": "i", "I": "i", "ı": "i", "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g", "Ü": "u", "ü": "u", "Ö": "o", "ö": "o", "Ç": "c", "ç": "c"}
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


import json as _json



def nottan_yetkilileri_ayir(ham_not):
    """Notlar sütunundan [YETKILILER:...] JSON listesini ve temiz görüşme notunu ayırır."""
    metin = str(ham_not or "").lstrip()
    if metin.startswith("[YETKILILER:"):
        satirlar = metin.split("\n", 1)
        ilk_satir = satirlar[0].strip()
        kalan_not = satirlar[1] if len(satirlar) > 1 else ""
        if ilk_satir.endswith("]"):
            json_kismi = ilk_satir[len("[YETKILILER:"):-1]
            try:
                yetkili_listesi = _json.loads(json_kismi)
                if isinstance(yetkili_listesi, list):
                    return yetkili_listesi, kalan_not
            except Exception:
                pass
    temiz = re.sub(r"^\[STIL:.*?\]\n?", "", str(ham_not or ""), flags=re.DOTALL)
    return [], temiz



def yetkililerle_not_birlestir(yetkili_listesi, temiz_not):
    """Yetkili listesi ile temiz görüşme notunu veritabanına kaydedilecek tek metne dönüştürür."""
    temiz_liste = [y for y in yetkili_listesi if str(y.get("ad", "")).strip()]
    if temiz_liste:
        json_str = _json.dumps(temiz_liste, ensure_ascii=False)
        return f"[YETKILILER:{json_str}]\n{temiz_not}"
    return temiz_not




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
    return {"İstanbul": ["Kartal", "Pendik", "Tuzla", "Ümraniye"], "Kayseri": ["Melikgazi", "Kocasinan", "Talas"]}, {}

TR_SEHIRLER, TR_ILCE_IDLER = turkiye_tum_il_ilceler()

@st.cache_data(ttl=86400)
def ilce_semtlerini_getir(il_adi, ilce_adi):
    if not il_adi or not ilce_adi or ilce_adi.startswith("Tüm İlçeler"):
        return []
    ilce_id = TR_ILCE_IDLER.get(f"{il_adi}_{ilce_adi}")
    if ilce_id:
        try:
            url = "https://turkiyeapi." + f"dev/api/v1/districts/{ilce_id}"
            resp = requests.get(url, timeout=8)
            if resp.status_code == 200:
                mahalleler = resp.json().get("data", {}).get("neighborhoods", [])
                temiz_liste = sorted(list(set([tr_capitalize(m["name"].replace("Mahallesi", "").replace("MAHALLESİ", "").strip()) for m in mahalleler if m.get("name")])))
                if temiz_liste:
                    return temiz_liste
        except Exception:
            pass
    ok_s, cevap_s = gemini_ile_yanit_uret(f"Türkiye {il_adi} ili {ilce_adi} ilçesinin tüm mahallelerini sadece virgülle ayırarak yaz.")
    if ok_s:
        return sorted(list(set([tr_capitalize(x.strip().replace("Mahallesi", "").strip()) for x in cevap_s.split(",") if x.strip()])))
    return []
# 4. PARÇA

@st.cache_data(ttl=86400)
def koordinattan_gercek_adres_bul(lat, lon):
    if lat is None or lon is None:
        return ""
    try:
        rev_url = "https://nominatim." + "openstreetmap.org/reverse"
        resp = requests.get(
            rev_url,
            params={"lat": lat, "lon": lon, "format": "json", "zoom": 18, "addressdetails": 1},
            headers={"User-Agent": "FirmaCRM/1.0"},
            timeout=5
        )
        if resp.status_code == 200:
            data = resp.json()
            adr_detay = data.get("address", {})
            mahalle = adr_detay.get("suburb") or adr_detay.get("neighbourhood") or adr_detay.get("quarter") or ""
            cadde = adr_detay.get("road") or adr_detay.get("pedestrian") or ""
            no = adr_detay.get("house_number") or ""
            cadde_tam = f"{cadde} No:{no}".strip() if (cadde and no) else cadde
            ilce = adr_detay.get("town") or adr_detay.get("district") or adr_detay.get("city_district") or ""
            il = adr_detay.get("province") or adr_detay.get("city") or ""
            parcalar = [p for p in [mahalle, cadde_tam, ilce, il] if p]
            if parcalar:
                return ", ".join(parcalar)
            return data.get("display_name", "")[:110]
    except Exception:
        pass
    return ""



def mesafe_hesapla_km(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return 9999.0
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def esnek_bolge_dogrula(adres, baslik, hedef_il, hedef_ilce, hedef_semt, semt_listesi, ozel_eslesme=False):
    tam_metin = ascii_normalize(f"{adres} {baslik}")
    norm_adres = ascii_normalize(adres)
    norm_il = ascii_normalize(hedef_il)
    norm_ilce = ascii_normalize(hedef_ilce) if not hedef_ilce.startswith("Tüm İlçeler") else ""
    norm_semt = ascii_normalize(hedef_semt) if (hedef_semt and hedef_semt != "Tüm Semtler") else ""

    for diger_il in TR_SEHIRLER.keys():
        d_il_norm = ascii_normalize(diger_il)
        if d_il_norm != norm_il and len(d_il_norm) > 3:
            if re.search(rf"\b{re.escape(d_il_norm)}\b", norm_adres[-35:]):
                return False, ""

    if not ozel_eslesme:
        if norm_il not in tam_metin and (not norm_ilce or norm_ilce not in tam_metin):
            return False, ""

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
# 5. PARÇA
def bolge_koordinat_getir(yer_adi):
    try:
        nom_url = "https://nominatim." + "openstreetmap.org/search"
        resp = requests.get(nom_url, params={"q": f"{yer_adi}, Türkiye", "format": "json", "limit": 1}, headers={"User-Agent": "FirmaCRM/1.0"}, timeout=6)
        if resp.status_code == 200 and resp.json():
            return f"@{resp.json()[0]['lat']},{resp.json()[0]['lon']},14z"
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
                    sonuclar.extend(response.json().get("places", []))
                    st.session_state["son_api_durumu"] = "OK"
                    break
                else:
                    st.session_state["son_api_durumu"] = f"Hata Kodu: {response.status_code} | Mesaj: {response.text[:160]}"
                    secili_key = SERPER_KEYS[(key_idx + deneme + 1) % len(SERPER_KEYS)]
                    headers['X-API-KEY'] = secili_key
                    time.sleep(2.0)
            except Exception as e:
                st.session_state["son_api_durumu"] = f"Bağlantı Hatası: {str(e)[:120]}"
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
    sorgu_listesi = [ozel_kelime.strip(), f"{ozel_kelime.strip()} {il_adi}", f"{ozel_kelime.strip()} {ilce_adi} {il_adi}"]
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
    for q_web in list(dict.fromkeys([s.strip() for s in sorgu_listesi if s.strip()])):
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
        except Exception:
            pass
    return bulunan_kartlar
# 6. PARÇA
def yandex_ve_ek_kaynak_ara(hedef_yer, sektor_sorgu, key_idx=0):
    url = "https://google." + "serper.dev/search"
    secili_key = SERPER_KEYS[key_idx % len(SERPER_KEYS)]
    headers = {'X-API-KEY': secili_key, 'Content-Type': 'application/json'}
    ek_sorgular = [
        f'site:yandex.com.tr/harita "{hedef_yer}" {sektor_sorgu}',
        f'site:kompass.com "{hedef_yer}" {sektor_sorgu}',
        f'site:turkticaret.net "{hedef_yer}" {sektor_sorgu}',
        f'"{hedef_yer}" {sektor_sorgu} telefon adres'
    ]
    bulunanlar = []
    for qs in ek_sorgular:
        try:
            resp = requests.post(url, headers=headers, json={"q": qs.strip(), "gl": "tr", "hl": "tr", "num": 20}, timeout=12)
            if resp.status_code == 200:
                for item in resp.json().get("organic", []):
                    baslik = item.get("title", "").split("-")[0].split("|")[0].strip()
                    ozet = item.get("snippet", "")
                    tel_eslesme = re.search(r"(0\s*\(?\d{3}\)?\s*\d{3}\s*\d{2}\s*\d{2})", ozet)
                    tel = tel_eslesme.group(1) if tel_eslesme else "Yok"
                    if len(baslik) > 3 and ascii_normalize(hedef_yer.split()[0]) in ascii_normalize(baslik + " " + ozet):
                        bulunanlar.append({
                            "cid": f"ek_{ascii_normalize(baslik)[:28]}",
                            "title": f"{baslik} [Web/Yandex]",
                            "address": f"{hedef_yer} ({ozet[:75]}...)",
                            "phoneNumber": tel,
                            "website": item.get("link", ""),
                            "latitude": None,
                            "longitude": None
                        })
            time.sleep(0.4)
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
        query = f'[out:json][timeout:25];(node["industrial"]({s},{w},{n},{e});way["industrial"]({s},{w},{n},{e});node["craft"]({s},{w},{n},{e});way["craft"]({s},{w},{n},{e});node["man_made"="works"]({s},{w},{n},{e}););out center;'
        ov_resp = requests.post(overpass_url, data={"data": query}, timeout=25)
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
            osm_sonuclar.append({
                "cid": f"osm_{el.get('id')}",
                "title": f"{ad} [OSM]",
                "address": f"{tags.get('addr:suburb', semt_adi)} {tags.get('addr:street', '')} {ilce_adi}/{il_adi}".strip(),
                "phoneNumber": tags.get("phone") or "Yok",
                "website": tags.get("website") or "",
                "latitude": lat,
                "longitude": lon
            })
        return osm_sonuclar
    except Exception:
        return []

def bolge_ic_noktalarini_getir(hedef_yer):
    ok_b, cevap_b = gemini_ile_yanit_uret(f"Türkiye '{hedef_yer}' içindeki sanayi sitelerini, iş merkezlerini ve caddeleri (en fazla 30 adet) sadece virgülle ayırarak yaz.")
    if ok_b:
        return [x.strip() for x in cevap_b.split(",") if x.strip()][:30]
    return []
# 7. PARÇA
def derin_firma_ara(hedef_yer, sektor_sorgu, arama_modu="Süper Derin", alt_semtler=None, ilerleme_cubugu=None, il_adi="", ilce_adi="", semt_adi="", ozel_kelime=""):
    sorgular = []
    dev_sektor_havuzu = ["sanayi ticaret ltd şti", "a.ş.", "fabrika", "üretim imalat", "atölye", "makine", "metal", "çelik", "plastik", "kalıp", "tekstil", "otomotiv", "yedek parça", "gıda", "ambalaj", "kimya", "elektrik", "elektronik", "otomasyon", "cnc torna", "lazer kesim", "mühendislik"]
    alfabe_ve_rakamlar = list("ABCDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ0123456789")

    tum_yerler = []
    gorulen_idler = set()
    gps_ll = bolge_koordinat_getir(hedef_yer) or bolge_koordinat_getir(il_adi)

    if ozel_kelime:
        for yer in google_bilgi_paneli_ara(ozel_kelime, il_adi, ilce_adi, semt_adi, 0):
            p_id = str(yer.get("cid") or yer.get("title") + yer.get("address", ""))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)
        sorgular.extend([f"{ozel_kelime}", f"{ozel_kelime} {il_adi}", f"{ozel_kelime} {hedef_yer}"])

    if "Hızlı" in arama_modu:
        sorgular.extend([f"{hedef_yer} {sektor_sorgu}".strip(), f"{hedef_yer} {sektor_sorgu} firmaları".strip()])
        max_sayfa, bot_sayisi, gecikme = 2, 3, 0.2
    elif "Yavaş" in arama_modu:
        if sektor_sorgu:
            sorgular.extend([f"{hedef_yer} {sektor_sorgu}", f"{hedef_yer} {sektor_sorgu} firmaları"])
        else:
            for anahtar in dev_sektor_havuzu[:15]:
                sorgular.append(f"{hedef_yer} {anahtar}")
        max_sayfa, bot_sayisi, gecikme = 3, 3, 0.4
    else:
        ic_caddeler = bolge_ic_noktalarini_getir(hedef_yer)
        if sektor_sorgu:
            sorgular.extend([f"{hedef_yer} {sektor_sorgu}", f"{hedef_yer} {sektor_sorgu} firmaları", f"{hedef_yer} {sektor_sorgu} üretim imalat"])
            for cad in ic_caddeler:
                sorgular.append(f"{cad} {hedef_yer} {sektor_sorgu}")
            for h in alfabe_ve_rakamlar:
                sorgular.append(f"{hedef_yer} {sektor_sorgu} {h}")
        else:
            for anahtar in dev_sektor_havuzu:
                sorgular.append(f"{hedef_yer} {anahtar}")
            for cad in ic_caddeler:
                sorgular.append(f"{cad} {hedef_yer} sanayi")
            for h in alfabe_ve_rakamlar:
                sorgular.append(f"{hedef_yer} {h}")
        max_sayfa, bot_sayisi, gecikme = 3, 2, 0.5

    benzersiz_sorgular = list(dict.fromkeys([s.strip() for s in sorgular if s.strip()]))
    gorevler = [(s, p, idx) for idx, s in enumerate(benzersiz_sorgular) for p in range(1, max_sayfa + 1)]
    toplam_gorev = len(gorevler) + 2
    tamamlanan = 0

    def calistir_ve_bekle(s, p, k_idx):
        res = tekil_harita_sorgusu(s, p, k_idx, gps_ll=gps_ll)
        time.sleep(gecikme)
        return res

    with ThreadPoolExecutor(max_workers=bot_sayisi) as executor:
        gelecek_sonuclar = {executor.submit(calistir_ve_bekle, s, p, k_idx): (s, p) for s, p, k_idx in gorevler}
        for future in as_completed(gelecek_sonuclar):
            tamamlanan += 1
            if ilerleme_cubugu is not None:
                ilerleme_cubugu.progress(min(tamamlanan / toplam_gorev, 0.90), text=f"Google Haritalar: {tamamlanan}/{len(gorevler)} sorgu | Bulunan: {len(tum_yerler)}")
            for yer in future.result():
                p_id = str(yer.get("cid") or yer.get("title") + yer.get("address", ""))
                if p_id not in gorulen_idler:
                    gorulen_idler.add(p_id)
                    tum_yerler.append(yer)

    if "Süper Derin" in arama_modu:
        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.94, text="OpenStreetMap taranıyor...")
        for yer in openstreetmap_firma_ara(il_adi, ilce_adi, semt_adi):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress(0.98, text="Yandex ve Ticaret Rehberleri taranıyor...")
        for yer in yandex_ve_ek_kaynak_ara(hedef_yer, sektor_sorgu, 0):
            p_id = str(yer.get("cid"))
            if p_id not in gorulen_idler:
                gorulen_idler.add(p_id)
                tum_yerler.append(yer)

    return tum_yerler
# 8. PARÇA


def ai_ile_derin_firma_kesfet(il_adi, ilce_adi, semt_adi, sektor_adi, ozel_kelime, kendi_hizmeti, secilen_ai_model, derinlik_seviyesi, alt_semtler, ilerleme_cubugu):
    hedef_yer = f"{semt_adi} {ilce_adi} {il_adi}".strip() if semt_adi else (f"{ilce_adi} {il_adi}".strip() if ilce_adi else il_adi)
    odak_listesi = []
    if ozel_kelime:
        odak_listesi.append(f"{hedef_yer} - {ozel_kelime}")
    if sektor_adi and sektor_adi != "Tümü (Genel)":
        odak_listesi.extend([
            f"{hedef_yer} - {sektor_adi} fabrikaları ve üreticileri",
            f"{hedef_yer} - {sektor_adi} atölyeleri ve imalathaneleri"
        ])
    else:
        endustriyel_kollar = [
            "Makine İmalat ve CNC Torna Atölyeleri",
            "Metal İşleme, Çelik Konstrüksiyon ve Sac Kesim",
            "Plastik Enjeksiyon, Kalıp ve Ambalaj Üreticileri",
            "Otomotiv Yan Sanayi ve Yedek Parça Fabrikaları",
            "Tekstil, Konfeksiyon ve Dokuma Fabrikaları",
            "Gıda Üretim Tesisleri ve Paketleme Fabrikaları",
            "Kimya, Boya ve Yapı Malzemeleri Üretim Tesisleri",
            "Elektrik, Elektronik ve Pano İmalat Firmaları",
            "Ahşap, Mobilya ve Cam İşleme Fabrikaları",
            "Sanayi Siteleri ve OSB İçindeki Üretim İşletmeleri"
        ]
        for kol in endustriyel_kollar:
            odak_listesi.append(f"{hedef_yer} - {kol}")

    if "Çok Derin" in derinlik_seviyesi and alt_semtler:
        for sm in alt_semtler[:15]:
            odak_listesi.append(f"{sm} Mahallesi ({ilce_adi}/{il_adi}) - Sanayi, İmalat ve Üretim Firmaları")

    bulunan_ham_yerler = []
    gorulen_isimler = set()
    toplam_adim = len(odak_listesi)
    st.session_state["son_api_durumu"] = "OK"

    yasakli_ifadeler = [
        "üzgünüm", "maalesef", "sorry", "can't help", "cannot", "veri tabanı", "veritabanı",
        "güncel bir liste", "yöntem", "google maps", "yellowpages", "118 co", "ticaret ve sanayi odası",
        "belediyesi", "rehber", "örnek", "abc ", "xyz ", "firma adı", "işletme adı", "listesi",
        "bulunmaktadır", "aşağıda", "not:", "bilgi yok", "belirtilmemiş", "mevcut değil", "erişimim yok",
        "sağlayamam", "yardımcı olamam", "web sitesi veya", "iletişim kanalları"
    ]

    for idx, odak in enumerate(odak_listesi):
        if ilerleme_cubugu is not None:
            ilerleme_cubugu.progress((idx + 1) / toplam_adim, text=f"🧠 {secilen_ai_model} tarıyor ({idx+1}/{toplam_adim}): {odak} | Bulunan: {len(bulunan_ham_yerler)}")
# buradan
        kesif_prompt = (
            f"Türkiye sanayi rehberi uzmanı olarak {odak} bölgesindeki bilinen gerçek işletmeleri listele.\n"
            f"Her satıra bir firma yaz ve bilgileri '|' işaretiyle ayır:\n"
            f"FİRMA ADI | AÇIK ADRES ({ilce_adi}/{il_adi}) | TELEFON | WEB SİTESİ\n"
            f"Not: Giriş veya açıklama cümlesi yazma, doğrudan firmaları sırala."
        )
        ok_ai, cevap_ai = coklu_ai_yanit_uret(kesif_prompt, secilen_ai_model)
        if not ok_ai:
            st.session_state["son_api_durumu"] = cevap_ai
        else:
            temiz_cevap = re.sub(r"<think>.*?</think>", "", cevap_ai, flags=re.DOTALL).strip()
            for satir in temiz_cevap.split("\n"):
                satir = re.sub(r"^[\d\-\*\•\.\)\s]+", "", satir).strip()
                if len(satir) < 8 or set(satir) <= {"-", "|", " ", ":"}:
                    continue
                if any(yk in satir.lower() for yk in yasakli_ifadeler):
                    continue

                if "|" in satir:
                    parcalar = [p.strip().replace("**", "") for p in satir.split("|")]
                elif " - " in satir:
                    parcalar = [p.strip().replace("**", "") for p in satir.split(" - ")]
                else:
                    continue

                f_ad = parcalar[0].strip()
                if len(f_ad) < 4 or len(f_ad) > 75 or f_ad.endswith(":") or f_ad.endswith("."):
                    continue

                f_adr = parcalar[1].strip() if len(parcalar) > 1 and parcalar[1].strip() else f"{ilce_adi}/{il_adi}".strip("/")
                if ascii_normalize(il_adi) not in ascii_normalize(f_adr):
                    f_adr = f"{f_adr} - {ilce_adi}/{il_adi}".strip(" -/")
                f_tel = parcalar[2].strip() if len(parcalar) > 2 and parcalar[2].strip() else "Yok"
                f_web = parcalar[3].strip() if len(parcalar) > 3 and "http" in parcalar[3].lower() else ""

                norm_key = ascii_normalize(f_ad)[:25]
                if norm_key and norm_key not in gorulen_isimler:
                    gorulen_isimler.add(norm_key)
                    bulunan_ham_yerler.append({
                        "cid": f"ai_{norm_key}_{ascii_normalize(ilce_adi or il_adi)}",
                        "title": f"{f_ad} [AI]",
                        "address": f_adr,
                        "phoneNumber": f_tel,
                        "website": f_web,
                        "latitude": None,
                        "longitude": None,
                        "ozel_eslesme": True
                    })

        time.sleep(0.4)

    return bulunan_ham_yerler











# 9. PARÇA
@st.cache_data(ttl=30, show_spinner=False)
def veritabanindan_tumunu_cek(db_modu="BULUT"):
    sabit_res = supabase.table("firmalar").select("*").in_("durum", ["SabitKonum", "AlarmAjanda"]).execute()
    tum_diger = []
    if db_modu == "YEREL":
        res_y = supabase.table("firmalar").select("*").not_.in_("durum", ["SabitKonum", "AlarmAjanda"]).order("id", desc=True).limit(50000).execute()
        tum_diger = res_y.data or []
    else:
        baslangic = 0
        while True:
            res_parca = supabase.table("firmalar").select("*").not_.in_("durum", ["SabitKonum", "AlarmAjanda"]).order("id", desc=True).range(baslangic, baslangic + 999).execute()
            veri_p = res_parca.data or []
            tum_diger.extend(veri_p)
            if len(veri_p) < 1000 or baslangic >= 49000:
                break
            baslangic += 1000


    gorulen_id = set()
    benzersiz_sonuc = []
    for satir in (sabit_res.data or []) + tum_diger:
        s_id = satir.get("id")
        if s_id not in gorulen_id:
            gorulen_id.add(s_id)
            benzersiz_sonuc.append(satir)
    return benzersiz_sonuc


tum_kayitlar = veritabanindan_tumunu_cek(AKTIF_DB_MODU)



ozel_klasor_kaydi = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_ozel_ana_klasorler"), None)
ozel_ana_klasorler = [x.strip() for x in (ozel_klasor_kaydi.get("notlar", "") if ozel_klasor_kaydi else "").split(",") if x.strip()]
if "Önemsiz" not in ozel_ana_klasorler:
    ozel_ana_klasorler.append("Önemsiz")

def ana_klasorleri_kaydet(yeni_liste):
    temiz = list(dict.fromkeys([x.strip() for x in yeni_liste if x.strip()]))
    veri_kl = {"place_id": "sabit_ozel_ana_klasorler", "firma_adi": "SABİT - ANA KLASÖRLER", "kategori_basligi": "Sabit", "bolge": "Sabit", "il": "Sabit", "ilce": "Sabit", "alt_klasor": "Sabit", "telefon": "Yok", "email": "Yok", "adres": "Sabit", "web_sitesi": "", "enlem": None, "boylam": None, "durum": "SabitKonum", "notlar": ", ".join(temiz)}
    supabase.table("firmalar").upsert([veri_kl], on_conflict="place_id").execute()

def kalici_havuz_oku(havuz_pid):
    res_h = supabase.table("firmalar").select("notlar").eq("place_id", havuz_pid).execute()
    if not res_h.data or not res_h.data[0].get("notlar"):
        return set()
    sonuc_set = set()
    for parca in str(res_h.data[0].get("notlar")).split(","):
        p = parca.strip()
        if p:
            sonuc_set.add(p)
    return sonuc_set

def kalici_havuz_kaydet(havuz_pid, id_kumesi):
    metin_id = ",".join(str(x).strip() for x in sorted(list(id_kumesi), key=str) if str(x).strip())
    mevcut_h = supabase.table("firmalar").select("id").eq("place_id", havuz_pid).execute()
    if mevcut_h.data:
        supabase.table("firmalar").update({"notlar": metin_id}).eq("place_id", havuz_pid).execute()
    else:
        veri_hv = {
            "place_id": havuz_pid,
            "firma_adi": f"SABİT - {havuz_pid}",
            "kategori_basligi": "Sabit",
            "bolge": "Sabit",
            "il": "Sabit",
            "ilce": "Sabit",
            "alt_klasor": "Sabit",
            "telefon": "Yok",
            "email": "Yok",
            "adres": "Sabit",
            "web_sitesi": "",
            "enlem": None,
            "boylam": None,
            "durum": "SabitKonum",
            "notlar": metin_id
        }
        supabase.table("firmalar").insert([veri_hv]).execute()
    st.cache_data.clear()



kayitli_liste = [k for k in tum_kayitlar if k["durum"] == "Kaydedildi"]
gorusulen_liste = [k for k in tum_kayitlar if k["durum"] == "Görüşüldü"]

for k_adi, v_deg in [("aktif_ekran", "home"), ("secili_il", "Tümü"), ("secili_ilce", "Tümü"), ("secili_alt_klasor", "Tümü")]:
    if k_adi not in st.session_state:
        st.session_state[k_adi] = st.query_params.get(k_adi, v_deg)

for _qp_k in ("aktif_ekran", "secili_il", "secili_ilce", "secili_alt_klasor"):
    _mevcut_deger = str(st.session_state.get(_qp_k, ""))
    if _mevcut_deger and st.query_params.get(_qp_k) != _mevcut_deger:
        st.query_params[_qp_k] = _mevcut_deger





# Global Alarm ve Randevu Verilerini Oku
alarm_kayitlari = [k for k in tum_kayitlar if k.get("durum") == "AlarmAjanda"]
simdi_tr = datetime.utcnow() + timedelta(hours=3)
simdi_str = simdi_tr.strftime("%Y-%m-%d %H:%M")

aktif_js_listesi = []
aktif_calan_alarmlar = []

for al in alarm_kayitlari:
    not_alani = al.get("notlar") or ""
    if "[AKTIF]" in not_alani:
        zaman_eslesme = re.search(r"\[ZAMAN:(.*?)\]", not_alani)
        if zaman_eslesme:
            z_deger = zaman_eslesme.group(1).strip()
            sessiz_deger = "true" if "[SESSIZ:True]" in not_alani else "false"
            temiz_baslik = al["firma_adi"].replace('"', "'").replace("\n", " ")
            temiz_aciklama = (al.get("adres") or "").replace('"', "'").replace("\n", " ")
            aktif_js_listesi.append(
                f'{{id: "{al["id"]}", zaman: "{z_deger}", baslik: "{temiz_baslik}", not: "{temiz_aciklama}", sessiz: {sessiz_deger}}}'
            )
 
            if simdi_str >= z_deger:
                aktif_calan_alarmlar.append(al)
                # Telefon ekranı kapalıyken bile sesli uyarı gitmesi için ntfy push bildirimi gönder (1 kez)
                if NTFY_KANAL and "[TELEFON_BILDIRIM_OK]" not in not_alani:
                    try:
                        requests.post(
                            "https://ntfy." + f"sh/{NTFY_KANAL}",
                            data=f"🚨 ALARM: {al['firma_adi']} ({al.get('adres', '')}) - Saat: {z_deger}".encode("utf-8"),
                            headers={
                                "Title": "Bulus Otomasyon Alarm",
                                "Priority": "urgent",
                                "Tags": "alarm_clock,rotating_light"
                            },
                            timeout=5
                        )
                        yeni_not_push = not_alani + "[TELEFON_BILDIRIM_OK]"
                        supabase.table("firmalar").update({"notlar": yeni_not_push}).eq("id", al["id"]).execute()
                    except Exception:
                        pass






if aktif_js_listesi:
    js_dizi_metni = "[" + ", ".join(aktif_js_listesi) + "]"
    components.html(
        f"""
        <script>
        (function() {{
            const alarmlar = {js_dizi_metni};
            const ustPencere = window.parent;
            const orijinalBaslik = ustPencere.document.title || "AI Firma Bulucu & CRM";
            let calanAlarm = null;
            let baslikToggle = false;

            if ("Notification" in ustPencere && ustPencere.Notification.permission === "default") {{
                ustPencere.Notification.requestPermission();
            }}

            function popupPencereAc(al) {{
                try {{
                    const p = ustPencere.open("", "CRM_ALARM_POPUP_" + al.id, "width=460,height=330,top=160,left=420,resizable=yes");
                    if (p) {{
                        p.document.open();
                        p.document.write(`
                            <!DOCTYPE html>
                            <html lang="tr">
                            <head>
                                <meta charset="UTF-8">
                                <title>🚨 ALARM: ${{al.baslik}}</title>
                                <style>
                                    @keyframes yanSon {{
                                        0% {{ background-color: #dc2626; }}
                                        50% {{ background-color: #7f1d1d; }}
                                        100% {{ background-color: #dc2626; }}
                                    }}
                                    body {{
                                        margin: 0; padding: 24px; font-family: 'Segoe UI', sans-serif;
                                        animation: yanSon 1s infinite; color: white; text-align: center;
                                        display: flex; flex-direction: column; justify-content: center; height: 100vh; box-sizing: border-box;
                                    }}
                                    .saat {{ font-size: 16px; background: rgba(0,0,0,0.35); padding: 6px 14px; border-radius: 20px; display: inline-block; margin-bottom: 12px; }}
                                    h1 {{ font-size: 24px; margin: 8px 0; }}
                                    p {{ font-size: 15px; opacity: 0.95; margin-bottom: 22px; }}
                                    button {{
                                        background: white; color: #b91c1c; border: none; padding: 12px 24px;
                                        font-size: 16px; font-weight: bold; border-radius: 8px; cursor: pointer;
                                        box-shadow: 0 4px 12px rgba(0,0,0,0.3);
                                    }}
                                </style>
                            </head>
                            <body>
                                <div><span class="saat">⏰ Vakit Geldi: ${{al.zaman}}</span></div>
                                <h1>🚨 ${{al.baslik}}</h1>
                                <p>${{al.not || "Planlanan randevu / alarm zamanı geldi!"}}</p>
                                <button onclick="window.opener.sessionStorage.setItem('susturuldu_${{al.id}}', '1'); window.close();">🔕 Sesi Sustur & Pencereyi Kapat</button>
                            </body>
                            </html>
                        `);
                        p.document.close();
                        p.focus();
                    }}
                }} catch (e) {{}}
            }}

            function melodiCal() {{
                try {{
                    const AudioCtx = ustPencere.AudioContext || ustPencere.webkitAudioContext;
                    const ctx = new AudioCtx();
                    [0, 0.25, 0.5].forEach((gecikme, i) => {{
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'triangle';
                        osc.frequency.setValueAtTime(i === 2 ? 1046 : 880, ctx.currentTime + gecikme);
                        gain.gain.setValueAtTime(0.35, ctx.currentTime + gecikme);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(ctx.currentTime + gecikme);
                        osc.stop(ctx.currentTime + gecikme + 0.18);
                    }});
                }} catch (e) {{}}
            }}

            function istanbulZamaniGetir() {{
                const simdi = new Date();
                const parcalar = new Intl.DateTimeFormat('sv-SE', {{
                    timeZone: 'Europe/Istanbul',
                    year: 'numeric', month: '2-digit', day: '2-digit',
                    hour: '2-digit', minute: '2-digit', hour12: false
                }}).format(simdi);
                return parcalar.replace('T', ' ').substring(0, 16);
            }}

            if (ustPencere.__crmAlarmInterval) {{
                clearInterval(ustPencere.__crmAlarmInterval);
            }}

            ustPencere.__crmAlarmInterval = setInterval(() => {{
                const suAn = istanbulZamaniGetir();
                for (let al of alarmlar) {{
                    if (suAn >= al.zaman && !ustPencere.sessionStorage.getItem("susturuldu_" + al.id)) {{
                        calanAlarm = al;
                        if (!ustPencere.sessionStorage.getItem("bildirim_atildi_" + al.id)) {{
                            ustPencere.sessionStorage.setItem("bildirim_atildi_" + al.id, "1");
                            popupPencereAc(al);
                            if ("Notification" in ustPencere && ustPencere.Notification.permission === "granted") {{
                                new ustPencere.Notification("🚨 ALARM: " + al.baslik, {{
                                    body: al.not || ("Saat: " + al.zaman + " - Randevu/Alarm Vakti Geldi!"),
                                    requireInteraction: true
                                }});
                            }}
                        }}
                        if (!al.sessiz) {{
                            melodiCal();
                        }}
                        break;
                    }}
                }}

                if (calanAlarm) {{
                    baslikToggle = !baslikToggle;
                    ustPencere.document.title = baslikToggle ? ("🚨 ALARM: " + calanAlarm.baslik) : "⚠️ VAKİT GELDİ! ⚠️";
                }} else {{
                    ustPencere.document.title = orijinalBaslik;
                }}
            }}, 2500);
        }})();
        </script>
        """,
        height=0
    )
if aktif_calan_alarmlar:
    st.markdown(
        """
        <style>
        @keyframes kirmiziYanSon {
            0% { background-color: #FF1E1E; box-shadow: 0 0 18px #FF1E1E; }
            50% { background-color: #7A0000; box-shadow: 0 0 6px #7A0000; }
            100% { background-color: #FF1E1E; box-shadow: 0 0 18px #FF1E1E; }
        }
        .alarm-uyari-kutusu {
            animation: kirmiziYanSon 0.9s infinite;
            color: white;
            padding: 18px 20px;
            border-radius: 10px;
            font-size: 19px;
            font-weight: bold;
            text-align: center;
            margin-bottom: 12px;
            border: 2px solid #FFFFFF;
        }
        </style>
        """,
        unsafe_allow_html=True
    )
    for calan in aktif_calan_alarmlar:
        not_metni = calan.get("notlar") or ""
        st.markdown(
            f"<div class='alarm-uyari-kutusu'>🚨 ALARM ÇALIYOR: {calan['firma_adi']} — ({calan.get('adres', '')})</div>",
            unsafe_allow_html=True
        )
        al_c1, al_c2, al_c3 = st.columns(3)
        if al_c1.button("🔕 Sesi Kapat (Sustur)", key=f"btn_sus_{calan['id']}", use_container_width=True):
            components.html(
                f"<script>window.parent.sessionStorage.setItem('susturuldu_{calan['id']}', '1');</script>",
                height=0
            )
            st.toast("🔕 Alarm sesi susturuldu.")
        if al_c2.button("💤 5 Dk Ertele", key=f"btn_ert_{calan['id']}", use_container_width=True):
            yeni_zaman = (simdi_tr + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
            guncel_not = re.sub(r"\[ZAMAN:.*?\]", f"[ZAMAN:{yeni_zaman}]", not_metni)
            supabase.table("firmalar").update({"notlar": guncel_not}).eq("id", calan["id"]).execute()
            components.html(
                f"<script>window.parent.sessionStorage.removeItem('susturuldu_{calan['id']}'); window.parent.sessionStorage.removeItem('bildirim_atildi_{calan['id']}');</script>",
                height=0
            )
            st.rerun()
        if al_c3.button("✅ Alarmı Durdur / Tamamla", key=f"btn_dur_{calan['id']}", type="primary", use_container_width=True):
            guncel_not = not_metni.replace("[AKTIF]", "[TAMAMLANDI]")
            supabase.table("firmalar").update({"notlar": guncel_not}).eq("id", calan["id"]).execute()
            components.html(
                f"<script>window.parent.sessionStorage.removeItem('susturuldu_{calan['id']}'); window.parent.sessionStorage.removeItem('bildirim_atildi_{calan['id']}');</script>",
                height=0
            )
            st.rerun()


import base64
import os



logo_html = ""
if os.path.exists("logo.png"):
    with open("logo.png", "rb") as f_img:
        b64_logo = base64.b64encode(f_img.read()).decode()
    logo_html = f'<img src="data:image/png;base64,{b64_logo}" style="width: 68px; height: 68px; border-radius: 50%; background: #FFFFFF; padding: 4px; border: 2px solid #00E5FF; box-shadow: 0 0 18px rgba(0, 229, 255, 0.55); object-fit: contain; flex-shrink: 0;" />'

st.markdown(
    f"""
<div style="display: flex; align-items: center; justify-content: center; gap: 18px; padding: 24px 20px 18px 20px; background: linear-gradient(180deg, rgba(15, 23, 42, 0.65) 0%, rgba(15, 23, 42, 0) 100%); border-bottom: 1px solid rgba(56, 189, 248, 0.25); margin-bottom: 16px; border-radius: 12px 12px 0 0;">
{logo_html}
<div style="display: flex; flex-direction: column; justify-content: center; align-items: center; text-align: center;">
<span style="font-size: 36px; font-weight: 800; letter-spacing: 0.4px; color: #FFFFFF; line-height: 1.15; font-family: 'Segoe UI', sans-serif;">Buluş Otomasyon</span>
<span style="font-size: 15.5px; font-weight: 700; letter-spacing: 3.5px; color: #00E5FF; text-transform: uppercase; margin-top: 5px; text-shadow: 0 0 10px rgba(0, 229, 255, 0.45); font-family: 'Segoe UI', sans-serif;">AKILLI İŞ PLATFORMU</span>
</div>
</div>
""",
    unsafe_allow_html=True
)


if AKTIF_DB_MODU == "YEREL":
    st.sidebar.warning("💻 **YEREL MOD AKTİF** (Çevrimdışı SQLite)")
    st.markdown(
        """
        <style>

        .yerel-mod-sabit-serit {
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            z-index: 999999;
            background: rgba(250, 204, 21, 0.16);
            backdrop-filter: blur(10px);
            -webkit-backdrop-filter: blur(10px);
            color: #FEF08A;
            text-align: center;
            font-family: 'Segoe UI', sans-serif;
            font-size: 13px;
            font-weight: 600;
            padding: 6px 14px;
            border-bottom: 1px solid rgba(250, 204, 21, 0.45);
            box-shadow: 0 2px 10px rgba(0, 0, 0, 0.25);
            letter-spacing: 0.3px;
        }



        .stApp {
            padding-top: 34px !important;
        }
        </style>
        <div class="yerel-mod-sabit-serit">
            ⚠️ DİKKAT: ŞU AN YEREL (ÇEVRİMDIŞI) MODDASINIZ — Yaptığınız değişiklikler buluta değil yerel diske kaydedilir.
        </div>
        """,
        unsafe_allow_html=True
    )
else:
    st.markdown('<style>.bulut-sag-ust-rozet{position:fixed;top:12px;right:18px;z-index:999999;background:rgba(15,23,42,0.85);border:1px solid rgba(34,197,94,0.45);color:#F8FAFC;font-family:"Segoe UI",sans-serif;font-size:12px;font-weight:600;padding:5px 12px;border-radius:999px;box-shadow:0 4px 12px rgba(0,0,0,0.3);pointer-events:none;}</style><div class="bulut-sag-ust-rozet">🟢 Bulut (Supabase)</div>', unsafe_allow_html=True)


calistigimiz_liste = [k for k in tum_kayitlar if k.get("durum") == "CalistigimizFirmalar"]




def yan_menu_agaci(liste, durum_kodu, baslik_ikon, baslik_adi, hedef_alan=st.sidebar, ayrac_koy=True):
    if ayrac_koy:
        hedef_alan.divider()
    aktif_klasor_mu = (st.session_state["aktif_ekran"] == durum_kodu)
    cekmece_key = f"cekmece_acik_{durum_kodu}"
    if cekmece_key not in st.session_state:
        st.session_state[cekmece_key] = False

    iller_listesi = sorted(list(set(k.get("il") or "Diğer" for k in liste)))
    if iller_listesi:
        c_ok, c_govde = hedef_alan.columns((0.14, 0.86), gap="small")
        ok_ikon = "▼" if st.session_state[cekmece_key] else "▶"
        if c_ok.button(ok_ikon, key=f"ok_btn_{durum_kodu}", use_container_width=True):
            st.session_state[cekmece_key] = not st.session_state[cekmece_key]
            st.rerun()
        if c_govde.button(
            f"{baslik_adi} ({len(liste)})",
            key=f"ana_menu_btn_{durum_kodu}",
            type="primary" if aktif_klasor_mu else "secondary",
            use_container_width=True
        ):
            st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": "Tümü", "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
            st.rerun()
    else:
        if hedef_alan.button(
            f"{baslik_adi} ({len(liste)})",
            key=f"ana_menu_btn_{durum_kodu}",
            type="primary" if aktif_klasor_mu else "secondary",
            use_container_width=True
        ):
            st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": "Tümü", "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
            st.rerun()

    if st.session_state[cekmece_key] and iller_listesi:
        for il in iller_listesi:
            il_f = [k for k in liste if (k.get("il") or "Diğer") == il]
            il_cekmece_key = f"il_cekmece_{durum_kodu}_{il}"
            if il_cekmece_key not in st.session_state:
                st.session_state[il_cekmece_key] = False

            il_aktif = (aktif_klasor_mu and st.session_state["secili_il"] == il and st.session_state["secili_ilce"] == "Tümü")
            ic_bos, ic_ok, ic_govde = hedef_alan.columns((0.06, 0.14, 0.80), gap="small")
            il_ok_ikon = "▼" if st.session_state[il_cekmece_key] else "▶"
            if ic_ok.button(il_ok_ikon, key=f"il_ok_{durum_kodu}_{il}", use_container_width=True):
                st.session_state[il_cekmece_key] = not st.session_state[il_cekmece_key]
                st.rerun()
            if ic_govde.button(f"{il} ({len(il_f)})", key=f"{durum_kodu}_il_{il}", type="primary" if il_aktif else "secondary", use_container_width=True):
                st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü"})
                st.rerun()

            if st.session_state[il_cekmece_key]:
                for ilce in sorted(list(set(k.get("ilce") or "Merkez" for k in il_f))):
                    ilce_f = [k for k in il_f if (k.get("ilce") or "Merkez") == ilce]
                    ilce_aktif = (aktif_klasor_mu and st.session_state["secili_il"] == il and st.session_state["secili_ilce"] == ilce and st.session_state["secili_alt_klasor"] == "Tümü")
                    b_ic, g_ic = hedef_alan.columns((0.14, 0.86), gap="small")
                    if g_ic.button(f"{ilce} ({len(ilce_f)})", key=f"{durum_kodu}_ic_{il}_{ilce}", type="primary" if ilce_aktif else "secondary", use_container_width=True):
                        st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": ilce, "secili_alt_klasor": "Tümü"})
                        st.rerun()
                    alt_klasorler = sorted(list(set((k.get("alt_klasor") or "Genel").strip() for k in ilce_f)))
                    if len(alt_klasorler) > 1 or (len(alt_klasorler) == 1 and alt_klasorler[0] != "Genel"):
                        for ak in alt_klasorler:
                            ak_cnt = len([k for k in ilce_f if (k.get("alt_klasor") or "Genel").strip() == ak])
                            ak_aktif = (aktif_klasor_mu and st.session_state["secili_il"] == il and st.session_state["secili_ilce"] == ilce and st.session_state["secili_alt_klasor"] == ak)
                            b_ak, g_ak = hedef_alan.columns((0.22, 0.78), gap="small")
                            if g_ak.button(f"• {ak} ({ak_cnt})", key=f"{durum_kodu}_ak_{il}_{ilce}_{ak}", type="primary" if ak_aktif else "secondary", use_container_width=True):
                                st.session_state.update({"aktif_ekran": durum_kodu, "secili_il": il, "secili_ilce": ilce, "secili_alt_klasor": ak})
                                st.rerun()



def kendi_bilgilerimi_kaydet(yeni_bilgi):
    import json as _jk
    veri_kb = {
        "place_id": "sabit_kendi_sirket_bilgim",
        "firma_adi": "SABİT - KENDİ ŞİRKET BİLGİM",
        "kategori_basligi": "Sabit",
        "bolge": "Sabit",
        "il": "Sabit",
        "ilce": "Sabit",
        "alt_klasor": "Sabit",
        "telefon": "Yok",
        "email": "Yok",
        "adres": "Sabit",
        "web_sitesi": "",
        "enlem": None,
        "boylam": None,
        "durum": "SabitKonum",
        "notlar": _jk.dumps(yeni_bilgi, ensure_ascii=False)
    }
    supabase.table("firmalar").upsert([veri_kb], on_conflict="place_id").execute()
    st.cache_data.clear()

def kendi_bilgilerimi_getir():
    import json as _jg
    varsayilan_kb = {"unvan": "Buluş Otomasyon", "tel": "0(536) 887 27 25", "email": "bulent@bulusotomasyon.com", "web": "https://bulusotomasyon.com", "adres": "Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL", "hizmetler": "Endüstriyel Elektronik Kart, Motor Sürücü, PLC Tamiri ve Otomasyon Çözümleri"}
    kayit_kb = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_kendi_sirket_bilgim"), None)
    if kayit_kb and kayit_kb.get("notlar"):
        try:
            okunan = _jg.loads(kayit_kb["notlar"])
            if isinstance(okunan, dict):
                varsayilan_kb.update(okunan)
        except Exception:
            pass
    return varsayilan_kb

if "benim_sirketim" not in st.session_state:
    st.session_state["benim_sirketim"] = kendi_bilgilerimi_getir()
mevcut_hizmet_metni = st.session_state["benim_sirketim"].get("hizmetler", "")

st.sidebar.markdown(
    """
    <style>
    section[data-testid="stSidebar"] div[data-testid="stVerticalBlockBorderWrapper"]:has(.ana-moduller-isaret) {
        border: 1.5px solid rgba(56, 189, 248, 0.45) !important;
        background-color: rgba(15, 23, 42, 0.45) !important;
        border-radius: 10px !important;
        padding: 10px 8px !important;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25) !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stHorizontalBlock"] {
        gap: 0px !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child button {
        border-top-right-radius: 0px !important;
        border-bottom-right-radius: 0px !important;
        border-right: none !important;
        padding-left: 4px !important;
        padding-right: 4px !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child button {
        border-top-left-radius: 0px !important;
        border-bottom-left-radius: 0px !important;
        justify-content: flex-start !important;
        padding-left: 10px !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2):not(:last-child) button {
        border-radius: 0px !important;
        border-right: none !important;
        padding-left: 3px !important;
        padding-right: 3px !important;
    }
    </style>
    """,
    unsafe_allow_html=True
)


with st.sidebar.container(border=True):
    st.markdown("<div class='ana-moduller-isaret' style='display:none;'></div>", unsafe_allow_html=True)
    for _m_kod, _m_ad in [
        ("home", "🏠 Ana Sayfa (Saat & Ajanda)"),
        ("firma_ekle", "➕ Firma Ekle / Düzenle"),
        ("arama", "🔍 Akıllı Firma Arama"),
        ("sunum", "🎯 Müşteri Sunum & PDF"),
        ("teklif", "💰 Bakım Onarım Teklifi")
    ]:
        if st.button(_m_ad, use_container_width=True, type="primary" if st.session_state["aktif_ekran"] == _m_kod else "secondary"):
            st.session_state.update({"aktif_ekran": _m_kod, "nd_panel_acik": False, "nd_aktif_place_id": None})
            st.rerun()

    yan_menu_agaci(calistigimiz_liste, "CalistigimizFirmalar", "", "Çalıştığımız Firmalar", hedef_alan=st.container(), ayrac_koy=False)



with st.sidebar.container(border=True):
    st.caption("📂 Potansiyel Müşteri Klasörleri")



    alt_kutu = st.container()
    yan_menu_agaci(kayitli_liste, "Kaydedildi", "", "Kayıtlı Firmalar", hedef_alan=alt_kutu, ayrac_koy=False)
    yan_menu_agaci(gorusulen_liste, "Görüşüldü", "", "Görüşülen Firmalar", hedef_alan=alt_kutu, ayrac_koy=False)

    for ozel_kl in ozel_ana_klasorler:
        if ozel_kl != "CalistigimizFirmalar":
            ozel_kl_liste = [k for k in tum_kayitlar if k.get("durum") == ozel_kl]
            yan_menu_agaci(ozel_kl_liste, ozel_kl, "", ozel_kl, hedef_alan=alt_kutu, ayrac_koy=False)




st.sidebar.markdown(
    """
    <style>
    section[data-testid="stSidebar"] div[data-testid="stVerticalBlockBorderWrapper"]:has(.yonetim-moduller-isaret) {
        border: 1.5px solid rgba(148, 163, 184, 0.35) !important;
        background-color: rgba(15, 23, 42, 0.45) !important;
        border-radius: 10px !important;
        padding: 10px 8px !important;
        margin-top: 8px !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stVerticalBlockBorderWrapper"]:has(.yonetim-moduller-isaret) summary p,
    section[data-testid="stSidebar"] div[data-testid="stVerticalBlockBorderWrapper"]:has(.yonetim-moduller-isaret) button p {
        font-size: 13.5px !important;
        font-weight: 600 !important;
        white-space: nowrap !important;
    }

    </style>
    """,
    unsafe_allow_html=True
)

with st.sidebar.container(border=True):
    st.markdown("<div class='yonetim-moduller-isaret' style='display:none;'></div>", unsafe_allow_html=True)
    st.caption("🛠️ Sistem & Yönetim Araçları")

    if st.session_state.get("klasor_islem_bildirim"):
        _kl_mesaj = st.session_state.pop("klasor_islem_bildirim")
        st.markdown(
            f"""
            <style>
            @keyframes bildirimKaybol {{
                0%, 82% {{ opacity: 1; max-height: 80px; margin-bottom: 8px; padding: 10px 14px; }}
                100% {{ opacity: 0; max-height: 0px; margin-bottom: 0px; padding: 0px 14px; overflow: hidden; }}
            }}
            .oto-kaybolan-bildirim {{
                animation: bildirimKaybol 8.5s forwards;
                background-color: rgba(22, 163, 74, 0.22);
                border: 1px solid rgba(34, 197, 94, 0.5);
                color: #86EFAC;
                border-radius: 8px;
                font-size: 13.5px;
                font-weight: 600;
            }}
            </style>
            <div class="oto-kaybolan-bildirim">{_kl_mesaj}</div>
            """,
            unsafe_allow_html=True
        )


    with st.expander("⚙️ Klasör Ekle / Düzenle / Sil", expanded=False):
        yeni_kl_adi = st.text_input("Yeni Ana Klasör Adı:", placeholder="Örn: Teklif, VIP, Bekleyen")
        if st.button("➕ Ana Klasör Oluştur", use_container_width=True):
            y_ad = yeni_kl_adi.strip()
            if not y_ad:
                st.warning("⚠️ Lütfen bir klasör adı yazın.")
            elif y_ad in ("Kaydedildi", "Görüşüldü", "CalistigimizFirmalar", "SabitKonum", "AlarmAjanda", "SunumArsiv", "TeklifArsiv") or y_ad in ozel_ana_klasorler:
                st.warning(f"⚠️ '{y_ad}' klasörü zaten mevcut.")
            else:
                ozel_ana_klasorler.append(y_ad)
                ana_klasorleri_kaydet(ozel_ana_klasorler)
                st.cache_data.clear()
                st.session_state["klasor_islem_bildirim"] = f"✅ '{y_ad}' klasörü oluşturuldu!"
                st.rerun()

        duzenlenebilir_klasorler = [k for k in ozel_ana_klasorler if k not in ("Önemsiz", "CalistigimizFirmalar")]
        if duzenlenebilir_klasorler:
            sec_duz_kl = st.selectbox("Düzenlenecek / Silinecek Klasör:", duzenlenebilir_klasorler)
            degisen_kl_adi = st.text_input("Yeni Adı:", value=sec_duz_kl, key="kl_rename_inp")
            k_b1, k_b2 = st.columns(2)
            if k_b1.button("✏️ Adını Değiştir", use_container_width=True):
                yeni_d_ad = degisen_kl_adi.strip()
                if yeni_d_ad and yeni_d_ad != sec_duz_kl:
                    supabase.table("firmalar").update({"durum": yeni_d_ad}).eq("durum", sec_duz_kl).execute()
                    ana_klasorleri_kaydet([yeni_d_ad if x == sec_duz_kl else x for x in ozel_ana_klasorler])
                    if st.session_state.get("aktif_ekran") == sec_duz_kl:
                        st.session_state["aktif_ekran"] = yeni_d_ad
                    st.cache_data.clear()
                    st.session_state["klasor_islem_bildirim"] = f"✏️ '{sec_duz_kl}' adı '{yeni_d_ad}' oldu!"
                    st.rerun()
            if k_b2.button("🗑️ Klasörü Sil", use_container_width=True):
                icindeki_sayi = len([k for k in tum_kayitlar if k.get("durum") == sec_duz_kl])
                if icindeki_sayi > 0:
                    supabase.table("firmalar").update({"durum": "Önemsiz"}).eq("durum", sec_duz_kl).execute()
                    bilgi_mesaji = f"🗑️ '{sec_duz_kl}' silindi; {icindeki_sayi} firma 'Önemsiz' klasörüne taşındı!"
                else:
                    bilgi_mesaji = f"🗑️ '{sec_duz_kl}' klasörü (boş) silindi!"

                ana_klasorleri_kaydet([x for x in ozel_ana_klasorler if x != sec_duz_kl])
                if st.session_state.get("aktif_ekran") == sec_duz_kl:
                    st.session_state["aktif_ekran"] = "Önemsiz"
                st.cache_data.clear()
                st.session_state["klasor_islem_bildirim"] = bilgi_mesaji
                st.rerun()

    if "benim_sirketim" not in st.session_state:
        try:
            st.session_state["benim_sirketim"] = kendi_bilgilerimi_getir()
        except Exception:
            st.session_state["benim_sirketim"] = {"unvan": "", "tel": "", "email": "", "web": "", "adres": "", "hizmetler": ""}



    with st.expander("💼 Firma / Hizmet Bilgim", expanded=False):
        st.caption("Teklif ve Sunum belgelerinizde otomatik çıkacak antet bilgileri:")
        benim_unvan = st.text_input("Şirket Unvanınız:", value=st.session_state["benim_sirketim"].get("unvan", ""))


        benim_tel = st.text_input("Telefonunuz:", value=st.session_state["benim_sirketim"]["tel"])
        benim_email = st.text_input("E-Postanız:", value=st.session_state["benim_sirketim"]["email"])
        benim_web = st.text_input("Web Siteniz:", value=st.session_state["benim_sirketim"]["web"])
        benim_adres = st.text_input("Adresiniz:", value=st.session_state["benim_sirketim"].get("adres", ""))
        benim_hizmet = st.text_area("Hizmetleriniz / Uzmanlık Alanınız:", value=st.session_state["benim_sirketim"]["hizmetler"], height=100)
        if st.button("💾 Bilgilerimi Kaydet", use_container_width=True):
            yeni_sb = {"unvan": benim_unvan, "tel": benim_tel, "email": benim_email, "web": benim_web, "adres": benim_adres, "hizmetler": benim_hizmet}
            st.session_state["benim_sirketim"] = yeni_sb
            kendi_bilgilerimi_kaydet(yeni_sb)
            st.success("Kaydedildi!")

    with st.expander("🔐 Kilit PIN Kodu Değiştir", expanded=False):
        with st.form("pin_degistir_form", clear_on_submit=True):
            pin_guv_cevap = st.text_input(
                f"🛡️ Güvenlik Sorusu ({GUVENLIK_SORUSU}):",
                type="password",
                placeholder="Cevabınızı yazın..."
            )
            yeni_pin_1 = st.text_input("🔢 Yeni Kilit PIN Kodu:", type="password", max_chars=8, placeholder="Örn: 1453")
            yeni_pin_2 = st.text_input("🔁 Yeni Kilit PIN Kodu (Tekrar):", type="password", max_chars=8, placeholder="Tekrar yazın...")
            if st.form_submit_button("💾 Yeni PIN Kodunu Kaydet", use_container_width=True):
                if pin_guv_cevap.strip().lower() != str(GUVENLIK_CEVABI).strip().lower():
                    st.error("❌ Güvenlik sorusu cevabı hatalı!")
                elif len(yeni_pin_1.strip()) < 4:
                    st.warning("⚠️ Kilit PIN kodu en az 4 karakter olmalıdır.")
                elif yeni_pin_1.strip() != yeni_pin_2.strip():
                    st.error("❌ Girdiğiniz yeni PIN kodları birbiriyle uyuşmuyor!")
                else:
                    yeni_sb_pin = dict(st.session_state["benim_sirketim"])
                    yeni_sb_pin["ozel_kilit_pin"] = yeni_pin_1.strip()
                    st.session_state["benim_sirketim"] = yeni_sb_pin
                    kendi_bilgilerimi_kaydet(yeni_sb_pin)
                    st.success("✅ Yeni kilit PIN kodunuz güvenle kaydedildi!")

    ot_c1, ot_c2 = st.columns(2, gap="small")
    if ot_c1.button("🔒 Ekranı Kilitle", use_container_width=True, key="btn_sidebar_kilitle"):
        st.session_state["ekran_kilitli"] = True
        st.rerun()
    if ot_c2.button("🚪 Çıkış Yap", use_container_width=True, key="btn_sidebar_cikis"):
        st.session_state["giris_yapildi"] = False
        st.session_state["ekran_kilitli"] = False
        st.session_state.update({"aktif_ekran": "home", "secili_il": "Tümü", "secili_ilce": "Tümü", "secili_alt_klasor": "Tümü", "nd_panel_acik": False})
        try:
            st.query_params.clear()
        except Exception:
            pass
        st.rerun()



with st.sidebar.container(border=True):
    st.caption("🗄️ Yedekleme & Veritabanı Modu")

    with st.expander("🗄️ Yedekle & Geri Yükle", expanded=False):


        def _tam_yedek_hazirla():
            kayitlar_yd = []
            ofset_yd = 0
            while True:
                res_yd = supabase.table("firmalar").select("*").order("id", desc=False).range(ofset_yd, ofset_yd + 999).execute()
                parca_yd = res_yd.data or []
                kayitlar_yd.extend(parca_yd)
                if len(parca_yd) < 1000 or ofset_yd >= 49000:
                    break
                ofset_yd += 1000
            simdi_yd = (datetime.utcnow() + timedelta(hours=3)).strftime("%d.%m.%Y %H:%M")
            paket_yd = {"yedek_tarihi": simdi_yd, "toplam_kayit": len(kayitlar_yd), "veriler": kayitlar_yd}
            json_bayt = _json.dumps(paket_yd, ensure_ascii=False, indent=2).encode("utf-8")

            satirlar_yd = []
            for r_y in kayitlar_yd:
                if r_y.get("durum") in ("SabitKonum", "AlarmAjanda", "SunumArsiv", "TeklifArsiv"):
                    continue
                satirlar_yd.append({
                    "Durum": r_y.get("durum", ""),
                    "İl": r_y.get("il", ""),
                    "İlçe": r_y.get("ilce", ""),
                    "Alt Klasör": r_y.get("alt_klasor", ""),
                    "Firma Adı": r_y.get("firma_adi", ""),
                    "Telefon": r_y.get("telefon", ""),
                    "E-Posta": r_y.get("email", ""),
                    "Web Sitesi": r_y.get("web_sitesi", ""),
                    "Adres": r_y.get("adres", ""),
                    "Notlar": r_y.get("notlar", "")
                })
            df_yd = pd.DataFrame(satirlar_yd)
            csv_bayt = df_yd.to_csv(index=False).encode("utf-8-sig")
            return json_bayt, csv_bayt, len(kayitlar_yd)

        if st.button("🔄 Yedek Dosyalarını Hazırla", use_container_width=True, key="btn_yedek_hazirla"):
            j_b, c_b, t_s = _tam_yedek_hazirla()
            st.session_state["hazir_yedek_json"] = j_b
            st.session_state["hazir_yedek_csv"] = c_b
            st.session_state["hazir_yedek_sayi"] = t_s

        if st.session_state.get("hazir_yedek_json"):
            t_damga = (datetime.utcnow() + timedelta(hours=3)).strftime("%Y%m%d_%H%M")
            st.download_button(
                f"📥 Tam Yedek İndir (.json • {st.session_state.get('hazir_yedek_sayi', 0)} Kayıt)",
                data=st.session_state["hazir_yedek_json"],
                file_name=f"Bulus_CRM_Tam_Yedek_{t_damga}.json",
                mime="application/json",
                use_container_width=True
            )
            st.download_button(
                "📊 Excel / CSV Listesi İndir",
                data=st.session_state["hazir_yedek_csv"],
                file_name=f"Bulus_CRM_Firma_Listesi_{t_damga}.csv",
                mime="text/csv",
                use_container_width=True
            )
        st.markdown("**📤 Güvenlik Korumalı Yedek Geri Yükleme**")
        if "yedek_yukleme_kilidi_acik" not in st.session_state:
            st.session_state["yedek_yukleme_kilidi_acik"] = False

        if not st.session_state["yedek_yukleme_kilidi_acik"]:
            with st.form("yedek_kilit_ac_form", clear_on_submit=True, border=False):
                guv_kilit_cevap = st.text_input(
                    f"🛡️ Güvenlik Sorusu ({GUVENLIK_SORUSU}):",
                    type="password",
                    placeholder="Geri yükleme seçeneklerini açmak için cevabı yazın..."
                )
                if st.form_submit_button("🔓 Yedek Geri Yükleme Kilidini Aç", use_container_width=True):
                    if guv_kilit_cevap.strip().lower() == str(GUVENLIK_CEVABI).strip().lower():
                        st.session_state["yedek_yukleme_kilidi_acik"] = True
                        st.rerun()
                    else:
                        st.error("❌ Güvenlik sorusu cevabı hatalı!")
        else:
            yk_ust1, yk_ust2 = st.columns((3, 1.2))
            yk_ust1.success("🔓 Yükleme Kilidi Açık")
            if yk_ust2.button("🔒 Kilitle", key="btn_yedek_kilitle_kapat", use_container_width=True):
                st.session_state["yedek_yukleme_kilidi_acik"] = False
                st.rerun()

            yedek_kaynak_secim = st.radio(
                "Geri Yükleme Kaynağı Seçin:",
                [
                    "1️⃣ Canlı Yerel Veritabanından Yükle (.db)",
                    "2️⃣ Eski Tarihli .json Yedek Dosyasından Yükle"
                ],
                key="yedek_geri_yukleme_kaynak_radio"
            )

            if yedek_kaynak_secim.startswith("1️⃣"):
                st.caption("Bilgisayarınızdaki yerel SQLite (`bulus_crm_yerel.db`) veritabanında kayıtlı olan verileri aktif ortama geri yükler.")
                if st.button("💻 Yerel Veritabanını Aktif Ortama Yükle", type="primary", use_container_width=True, key="btn_yr_direkt_yukle"):
                    try:
                        yerel_okuyucu = _YerelSQLiteClient("bulus_crm_yerel.db")
                        yr_kayitlar = yerel_okuyucu.table("firmalar").select("*").limit(50000).execute().data or []
                        temiz_yr = [{k: v for k, v in r.items() if k != "id"} for r in yr_kayitlar if r.get("place_id")]
                        if not temiz_yr:
                            st.warning("⚠️ Yerel veritabanı dosyası şu an boş görünüyor.")
                        else:
                            for i_yr in range(0, len(temiz_yr), 100):
                                supabase.table("firmalar").upsert(temiz_yr[i_yr:i_yr + 100], on_conflict="place_id").execute()
                            st.session_state["yedek_yukleme_kilidi_acik"] = False
                            st.cache_data.clear()
                            st.success(f"✅ Yerel veritabanındaki {len(temiz_yr)} kayıt başarıyla geri yüklendi!")
                            time.sleep(0.8)
                            st.rerun()
                    except Exception as e_yr_y:
                        st.error(f"Yerel yükleme hatası: {e_yr_y}")
            else:
                yuklenen_yedek_dosya = st.file_uploader("📁 .json Yedek Dosyasını Seçin:", type=["json"], key="upl_yedek_json")
                if yuklenen_yedek_dosya is not None:
                    try:
                        ham_json_str = yuklenen_yedek_dosya.getvalue().decode("utf-8")
                        icerik_obj = _json.loads(ham_json_str)
                        yedek_tarih_bilgi = icerik_obj.get("yedek_tarihi", "Bilinmeyen Tarih") if isinstance(icerik_obj, dict) else "Bilinmeyen Tarih"
                        aktarilacak_liste = icerik_obj.get("veriler") if isinstance(icerik_obj, dict) else icerik_obj

                        bugun_tr_str = (datetime.utcnow() + timedelta(hours=3)).strftime("%d.%m.%Y")
                        eski_mi = (yedek_tarih_bilgi != "Bilinmeyen Tarih" and not str(yedek_tarih_bilgi).startswith(bugun_tr_str))

                        eski_onay_chk = True
                        if eski_mi:
                            st.warning(
                                f"⚠️ **TARİH UYARISI:** Seçtiğiniz bu yedek dosyası **`{yedek_tarih_bilgi}`** tarihli **ESKİ BİR YEDEKTİR!**"
                            )
                            eski_onay_chk = st.checkbox(f"⚠️ {yedek_tarih_bilgi} tarihli eski yedek olduğunu onaylıyorum.", key="chk_eski_yedek_onay")
                        else:
                            st.info(f"📅 Yedek Tarihi: **{yedek_tarih_bilgi}** | Toplam Kayıt: **{len(aktarilacak_liste or [])}**")

                        if st.button("⚠️ Seçili .json Yedeğini Veritabanına Aktar", type="primary", use_container_width=True, key="btn_js_direkt_yukle"):
                            if not eski_onay_chk:
                                st.warning("⚠️ Lütfen önce eski tarihli yedek onay kutusunu işaretleyin.")
                            elif not aktarilacak_liste:
                                st.warning("⚠️ Yedek dosyası boş görünüyor.")
                            else:
                                temiz_satirlar = []
                                for s_item in aktarilacak_liste:
                                    kopya = {k: v for k, v in s_item.items() if k != "id"}
                                    if kopya.get("place_id"):
                                        temiz_satirlar.append(kopya)
                                for i_b in range(0, len(temiz_satirlar), 100):
                                    supabase.table("firmalar").upsert(temiz_satirlar[i_b:i_b + 100], on_conflict="place_id").execute()
                                st.session_state["yedek_yukleme_kilidi_acik"] = False
                                st.cache_data.clear()
                                st.success(f"✅ {yedek_tarih_bilgi} tarihli yedekten {len(temiz_satirlar)} kayıt başarıyla yüklendi!")
                                time.sleep(0.8)
                                st.rerun()
                    except Exception as e_yd:
                        st.error(f"Yedek dosyası okuma hatası: {e_yd}")



    if AKTIF_DB_MODU == "YEREL":
        st.markdown(
            """
            <div style="
                background: rgba(250, 204, 21, 0.14);
                border: 1px solid rgba(250, 204, 21, 0.4);
                color: #FEF08A;
                font-size: 12.5px;
                font-weight: 600;
                padding: 5px 10px;
                border-radius: 6px;
                margin-bottom: 8px;
            ">Aktif Mod: 💻 YEREL (Offline)</div>
            """,
            unsafe_allow_html=True
        )
    else:
        st.markdown(
            """
            <div style="
                background: rgba(34, 197, 94, 0.14);
                border: 1px solid rgba(34, 197, 94, 0.35);
                color: #86EFAC;
                font-size: 12.5px;
                font-weight: 600;
                padding: 5px 10px;
                border-radius: 6px;
                margin-bottom: 8px;
            ">Aktif Mod: ☁️ BULUT (Supabase)</div>
            """,
            unsafe_allow_html=True
        )

    st.markdown(
        """
        <style>
        div[data-testid="stSidebar"] button[title="Show password text"],
        div[data-testid="stSidebar"] button[aria-label="Show password text"] {
            display: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True
    )

    with st.expander("⚙️ Mod Değiştir & Eşitle", expanded=False):
        with st.form("db_mod_ve_sync_form", clear_on_submit=True, border=False):
            guv_mod_cevap = st.text_input(
                f"🛡️ Güvenlik ({GUVENLIK_SORUSU}):",
                type="password",
                placeholder="İşlem için cevabı yazın..."
            )
            mod_btn_metin = "💻 Yerel (Çevrimdışı) Moda Geç" if AKTIF_DB_MODU == "BULUT" else "☁️ Bulut (Supabase) Moduna Dön"
            btn_mod_degis = st.form_submit_button(mod_btn_metin, use_container_width=True)

            btn_b2y, btn_y2b = False, False
            if SUPABASE_URL and SUPABASE_KEY:
                sync_c1, sync_c2 = st.columns(2)
                btn_b2y = sync_c1.form_submit_button("☁️ ➡️ 💻 Buluttan Yerele", use_container_width=True)
                btn_y2b = sync_c2.form_submit_button("💻 ➡️ ☁️ Yerelden Buluta", use_container_width=True)

            if btn_mod_degis or btn_b2y or btn_y2b:
                if guv_mod_cevap.strip().lower() != str(GUVENLIK_CEVABI).strip().lower():
                    st.error("❌ Güvenlik sorusu cevabı hatalı!")
                elif btn_mod_degis:
                    st.session_state["aktif_db_modu"] = "YEREL" if AKTIF_DB_MODU == "BULUT" else "BULUT"
                    st.cache_data.clear()
                    st.rerun()
                elif btn_b2y:
                    try:
                        sb_kaynak = create_client(SUPABASE_URL, SUPABASE_KEY)
                        yerel_hedef = _YerelSQLiteClient("bulus_crm_yerel.db")
                        tum_b_veri = []
                        ofset_b = 0
                        while True:
                            parca_b = sb_kaynak.table("firmalar").select("*").order("id", desc=False).range(ofset_b, ofset_b + 999).execute().data or []
                            tum_b_veri.extend(parca_b)
                            if len(parca_b) < 1000:
                                break
                            ofset_b += 1000
                        temiz_b = [{k: v for k, v in r.items() if k != "id"} for r in tum_b_veri if r.get("place_id")]
                        if temiz_b:
                            yerel_hedef.table("firmalar").upsert(temiz_b, on_conflict="place_id").execute()
                        st.cache_data.clear()
                        st.success(f"✅ {len(temiz_b)} kayıt (şifre & PIN dahil) yerel diske eşitlendi!")
                    except Exception as e_sy1:
                        st.error(f"Eşitleme hatası: {e_sy1}")
                elif btn_y2b:
                    try:
                        yerel_kaynak = _YerelSQLiteClient("bulus_crm_yerel.db")
                        sb_hedef = create_client(SUPABASE_URL, SUPABASE_KEY)
                        tum_y_veri = yerel_kaynak.table("firmalar").select("*").limit(50000).execute().data or []
                        temiz_y = [{k: v for k, v in r.items() if k != "id"} for r in tum_y_veri if r.get("place_id")]
                        for i_sy in range(0, len(temiz_y), 100):
                            sb_hedef.table("firmalar").upsert(temiz_y[i_sy:i_sy + 100], on_conflict="place_id").execute()
                        st.cache_data.clear()
                        st.success(f"✅ {len(temiz_y)} yerel kayıt buluta aktarıldı!")
                    except Exception as e_sy2:
                        st.error(f"Eşitleme hatası: {e_sy2}")



# 10. PARÇA





if st.session_state["aktif_ekran"] == "home":
   
   
    st.markdown(
    """
    <div style="display: flex; align-items: center; gap: 10px; background: rgba(30, 41, 59, 0.65); border-left: 4px solid #00E5FF; padding: 8px 14px; border-radius: 0 8px 8px 0; margin-bottom: 12px;">
        <span style="font-size: 18px; font-weight: 600; color: #E2E8F0; font-family: 'Segoe UI', sans-serif;">
            🏠 Ana Sayfa — Canlı Saat, Takvim & Akıllı Alarm
        </span>
    </div>
    """,
    unsafe_allow_html=True
)


    # Canlı Akan Dijital Saat Bileşeni (Kurumsal Gece Mavisi Tasarım)
    components.html(
        """
        <div style="
            position: relative;
            background: linear-gradient(145deg, #0A1320 0%, #111F33 55%, #162842 100%);
            border: 1px solid rgba(125, 211, 252, 0.24);
            border-radius: 14px;
            padding: 20px 28px 18px 28px;
            font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
            box-shadow: 0 10px 28px rgba(0, 0, 0, 0.38), inset 0 1px 0 rgba(255, 255, 255, 0.06);
            overflow: hidden;
        ">
            <div style="
                position: absolute;
                top: 0; left: 18%; right: 18%; height: 2px;
                background: linear-gradient(90deg, transparent 0%, rgba(125, 211, 252, 0.65) 50%, transparent 100%);
            "></div>

            <div style="display: flex; align-items: baseline; justify-content: center; gap: 4px; margin-bottom: 12px;">
                <span id="canli-saat-dk" style="
                    font-size: 50px;
                    font-weight: 800;
                    color: #F8FAFC;
                    letter-spacing: 3px;
                    line-height: 1;
                    font-variant-numeric: tabular-nums;
                    text-shadow: 0 2px 14px rgba(125, 211, 252, 0.18);
                ">--:--</span>
                <span id="canli-saniye" style="
                    font-size: 23px;
                    font-weight: 700;
                    color: #7DD3FC;
                    background: rgba(125, 211, 252, 0.10);
                    border: 1px solid rgba(125, 211, 252, 0.22);
                    padding: 3px 9px;
                    border-radius: 7px;
                    margin-left: 6px;
                    letter-spacing: 1.5px;
                    font-variant-numeric: tabular-nums;
                ">--</span>
            </div>

            <div style="
                border-top: 1px solid rgba(148, 163, 184, 0.14);
                padding-top: 11px;
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 12px;
                flex-wrap: wrap;
            ">
                <span id="canli-tarih" style="
                    font-size: 14.5px;
                    font-weight: 600;
                    color: #CBD5E1;
                    letter-spacing: 0.4px;
                ">Yükleniyor...</span>
                <span style="
                    font-size: 11px;
                    font-weight: 700;
                    color: #7DD3FC;
                    background: rgba(15, 23, 42, 0.75);
                    border: 1px solid rgba(125, 211, 252, 0.2);
                    padding: 2px 10px;
                    border-radius: 999px;
                    letter-spacing: 0.8px;
                ">İSTANBUL • TR</span>
            </div>
        </div>
        <script>
        function saatiGuncelle() {
            const simdi = new Date();
            const saatStr = simdi.toLocaleTimeString('tr-TR', { timeZone: 'Europe/Istanbul', hour12: false });
            const parcalar = saatStr.split(':');
            const tarihStr = simdi.toLocaleDateString('tr-TR', { timeZone: 'Europe/Istanbul', weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });
            if (parcalar.length === 3) {
                document.getElementById('canli-saat-dk').innerText = parcalar[0] + ':' + parcalar[1];
                document.getElementById('canli-saniye').innerText = parcalar[2];
            } else {
                document.getElementById('canli-saat-dk').innerText = saatStr;
            }
            document.getElementById('canli-tarih').innerText = '📅 ' + tarihStr;
        }
        saatiGuncelle();
        setInterval(saatiGuncelle, 1000);
        </script>
        """,
        height=145
    )



    sol_takvim_col, sag_alarm_col = st.columns((1.1, 1.3))

    with sol_takvim_col:
        st.subheader("📅 Takvim & Randevu Günü Seç")
        secilen_tarih = st.date_input("Tarih Seçin:", value=simdi_tr.date(), format="DD.MM.YYYY", key="ajanda_tarih_sec")
        secilen_tarih_str = secilen_tarih.strftime("%Y-%m-%d")

        gunun_kayitlari = [
            al for al in alarm_kayitlari
            if f"[ZAMAN:{secilen_tarih_str}" in (al.get("notlar") or "")
        ]

        st.markdown(f"**📌 {secilen_tarih.strftime('%d.%m.%Y')} Tarihli Randevu & Alarmlar ({len(gunun_kayitlari)}):**")
        if not gunun_kayitlari:
            st.info("Bu tarihte kayıtlı randevu veya alarm bulunmuyor.")
        else:
            for gk in sorted(gunun_kayitlari, key=lambda x: x.get("notlar", "")):
                not_ham = gk.get("notlar") or ""
                z_bul = re.search(r"\[ZAMAN:(.*?)\]", not_ham)
                tam_zaman = z_bul.group(1).strip() if z_bul else f"{secilen_tarih_str} 09:00"
                tarih_parca, saat_parca = tam_zaman.split(" ") if " " in tam_zaman else (secilen_tarih_str, "09:00")
                durum_ikon = "🔔 Aktif" if "[AKTIF]" in not_ham else "✅ Tamamlandı"
                sessiz_durum = "[SESSIZ:True]" in not_ham
                sessiz_ikon = "🔕 Sessiz" if sessiz_durum else "🔊 Sesli"

                with st.container(border=True):
                    c_g1, c_g2 = st.columns((3.6, 1))
                    c_g1.markdown(f"**⏰ {saat_parca} — {gk['firma_adi']}** (`{durum_ikon}` | `{sessiz_ikon}`)")
                    if gk.get("adres"):
                        c_g1.caption(f"📝 {gk['adres']}")
                    if c_g2.button("🗑️ Sil", key=f"del_al_{gk['id']}", use_container_width=True):
                        supabase.table("firmalar").delete().eq("id", gk["id"]).execute()
                        st.rerun()

                    with st.expander("✏️ Randevu / Alarmı Düzenle", expanded=False):
                        duz_baslik = st.text_input("Başlık:", value=gk["firma_adi"], key=f"duz_al_ad_{gk['id']}")
                        duz_aciklama = st.text_input("Not / Açıklama:", value=gk.get("adres") or "", key=f"duz_al_not_{gk['id']}")
                        dc1, dc2 = st.columns(2)
                        mevcut_t_obj = datetime.strptime(tarih_parca, "%Y-%m-%d").date()
                        mevcut_s_obj = datetime.strptime(saat_parca, "%H:%M").time()
                        duz_tarih = dc1.date_input("Tarih:", value=mevcut_t_obj, format="DD.MM.YYYY", key=f"duz_al_t_{gk['id']}")
                        duz_saat = dc2.time_input("Saat:", value=mevcut_s_obj, step=60, key=f"duz_al_s_{gk['id']}")
                        duz_sessiz = st.toggle("🔕 Sessiz Alarm", value=sessiz_durum, key=f"duz_al_ses_{gk['id']}")

                        if st.button("💾 Değişiklikleri Kaydet", key=f"btn_duz_al_{gk['id']}", type="primary", use_container_width=True):
                            yeni_z = f"{duz_tarih.strftime('%Y-%m-%d')} {duz_saat.strftime('%H:%M')}"
                            yeni_not_kodu = f"[AKTIF][ZAMAN:{yeni_z}][SESSIZ:{duz_sessiz}]"
                            supabase.table("firmalar").update({
                                "firma_adi": duz_baslik.strip(),
                                "adres": duz_aciklama.strip(),
                                "notlar": yeni_not_kodu
                            }).eq("id", gk["id"]).execute()
                            components.html(
                                f"<script>window.parent.sessionStorage.removeItem('susturuldu_{gk['id']}'); window.parent.sessionStorage.removeItem('bildirim_atildi_{gk['id']}');</script>",
                                height=0
                            )
                            st.success("✅ Alarm güncellendi!")
                            time.sleep(0.5)
                            st.rerun()

    with sag_alarm_col:
        st.subheader("⏰ Randevu & Alarm İşlemleri")
        with st.expander("➕ Yeni Randevu / Alarm Kur", expanded=False):
            al_baslik = st.text_input("Randevu / Alarm Başlığı*:", placeholder="Örn: ABC Makina Ziyareti veya Teklif Araması")
            al_aciklama = st.text_input("Not / Açıklama (İsteğe Bağlı):", placeholder="Örn: PLC yedekleme cihazını yanına al")
            t_c1, t_c2 = st.columns(2)
            al_tarih = t_c1.date_input("Alarm Tarihi:", value=secilen_tarih, format="DD.MM.YYYY", key="yeni_al_tarih")
            al_saat = t_c2.time_input("Alarm Saati:", value=(simdi_tr + timedelta(minutes=15)).time(), step=60, key="yeni_al_saat")

            s_c1, s_c2 = st.columns(2)
            sessiz_mod = s_c1.toggle("🔕 Sessiz Alarm (Sadece Kırmızı Uyarı)", value=False)
            if s_c2.button("🔔 Ses & Masaüstü Bildirimi Aç", use_container_width=True):
                components.html(
                    """
                    <script>
                    const ust = window.parent;
                    if ("Notification" in ust) {
                        ust.Notification.requestPermission();
                    }
                    const AudioCtx = ust.AudioContext || ust.webkitAudioContext;
                    const ctx = new AudioCtx();
                    const osc = ctx.createOscillator();
                    osc.type = 'triangle';
                    osc.frequency.setValueAtTime(880, ctx.currentTime);
                    osc.connect(ctx.destination);
                    osc.start();
                    setTimeout(() => { osc.stop(); }, 450);
                    </script>
                    """,
                    height=0
                )
                st.toast("✅ Ses ve masaüstü bildirim izni aktifleştirildi!")

            if st.button("💾 Randevuyu & Alarmı Kaydet", type="primary", use_container_width=True):
                if al_baslik.strip():
                    hedef_zaman_str = f"{al_tarih.strftime('%Y-%m-%d')} {al_saat.strftime('%H:%M')}"
                    alarm_veri = {
                        "place_id": f"alarm_{int(time.time() * 1000)}",
                        "firma_adi": al_baslik.strip(),
                        "kategori_basligi": "Ajanda",
                        "bolge": "Ajanda",
                        "il": "Ajanda",
                        "ilce": "Ajanda",
                        "alt_klasor": "Ajanda",
                        "telefon": "Yok",
                        "email": "Yok",
                        "adres": al_aciklama.strip(),
                        "web_sitesi": "",
                        "enlem": None,
                        "boylam": None,
                        "durum": "AlarmAjanda",
                        "notlar": f"[AKTIF][ZAMAN:{hedef_zaman_str}][SESSIZ:{sessiz_mod}]"
                    }
                    supabase.table("firmalar").upsert([alarm_veri], on_conflict="place_id").execute()
                    st.success(f"✅ '{al_baslik.strip()}' için {al_tarih.strftime('%d.%m.%Y')} {al_saat.strftime('%H:%M')} saatine alarm kuruldu!")
                    time.sleep(0.7)
                    st.rerun()
                else:
                    st.warning("Lütfen bir randevu veya alarm başlığı yazın.")

    st.divider()




    # basla
    
    st.subheader("📋 Yaklaşan Tüm Aktif Alarmlar & Randevular")
    aktif_liste = [al for al in alarm_kayitlari if "[AKTIF]" in (al.get("notlar") or "")]
    if not aktif_liste:
        st.caption("Şu anda bekleyen aktif alarm bulunmuyor.")
    else:
        for ak_al in sorted(aktif_liste, key=lambda x: x.get("notlar", "")):
            z_b = re.search(r"\[ZAMAN:(.*?)\]", ak_al.get("notlar") or "")
            z_yazi = z_b.group(1).strip() if z_b else ""
            st.markdown(
    f"<div style='color: #FACC15; font-size: 16px; font-weight: 600; margin-bottom: 6px;'>⏰ {z_yazi} — {ak_al['firma_adi']} {('(' + ak_al['adres'] + ')') if ak_al.get('adres') else ''}</div>",
    unsafe_allow_html=True
)






        # # buradan
    def _nd_secimi_tamamen_sifirla():
        """Çekmece kapanınca: hiçbir not seçili olmasın (butona basılmış gibi)."""
        st.session_state["nd_panel_acik"] = False
        st.session_state["nd_aktif_place_id"] = None
        st.session_state["nd_view_nesil"] = int(st.session_state.get("nd_view_nesil", 0)) + 1
        for _k in list(st.session_state.keys()):
            if str(_k).startswith("nd_duzenle_modu_"):
                st.session_state[_k] = False

    if st.query_params.get("nd_sifirla") == "1":
        _nd_secimi_tamamen_sifirla()
        del st.query_params["nd_sifirla"]

    nd_acik_kalacak = st.session_state.get("nd_panel_acik", False)
    if not nd_acik_kalacak:
        # Panel kapalıyken seçim asla canlı kalmasın
        if st.session_state.get("nd_aktif_place_id") is not None:
            st.session_state["nd_aktif_place_id"] = None
            st.session_state["nd_view_nesil"] = int(st.session_state.get("nd_view_nesil", 0)) + 1


    @st.dialog("⚠️ Not Defteri Silme Onayı")
    def not_defteri_sil_onay(silinecek_db_id, sekme_baslik, sonraki_pid):
        st.warning(f"**'{sekme_baslik}'** sekmesi ve içindeki tüm notlar kalıcı olarak silinecektir. Emin misiniz?")
        nc1, nc2 = st.columns(2)

        if nc1.button("✅ Tamam, Sil", type="primary", use_container_width=True):
            supabase.table("firmalar").delete().eq("id", silinecek_db_id).execute()
            st.cache_data.clear()
            st.session_state["nd_panel_acik"] = True
            st.session_state["nd_aktif_place_id"] = sonraki_pid
            st.session_state["nd_islem_bildirim"] = f"🗑️ '{sekme_baslik}' not sekmesi kalıcı olarak silindi!"
            st.rerun()


        if nc2.button("❌ Vazgeç", use_container_width=True):
            st.session_state["nd_panel_acik"] = True
            st.rerun()
    




    not_sekmeleri = [
        k for k in tum_kayitlar
        if k.get("place_id") == "sabit_ana_sayfa_not_defteri"
        or str(k.get("place_id", "")).startswith("sabit_not_sekme_")
    ]
    
    not_sekmeleri = sorted(
        not_sekmeleri,
        key=lambda x: (
            0 if x.get("place_id") == "sabit_ana_sayfa_not_defteri" else 1,
            int(re.search(r"(\d+)$", str(x.get("place_id", ""))).group(1)) if re.search(r"(\d+)$", str(x.get("place_id", ""))) else x.get("id", 0)
        )
    )



    # Oturum kontrollü not defteri paneli (expander yok → kapatınca seçim kesin sıfırlanır)
    _nd_baslik = f"📝 Kişisel Zengin Not Defteri & Hızlı Linkler ({len(not_sekmeleri)} Sekme)"
    _nd_ac = bool(st.session_state.get("nd_panel_acik", False))

    st.markdown(
        """
        <style>
        /* Not defteri paneli çerçevesi */
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.nd-panel-marker) {
            border: 1.5px solid #475569 !important;
            border-radius: 12px !important;
            background: rgba(15, 23, 42, 0.40) !important;
            padding: 4px 10px 12px 10px !important;
            margin: 4px 0 12px 0 !important;
            box-shadow: 0 4px 14px rgba(0,0,0,0.22) !important;
        }
        /* Küçük ok butonu — başlığa bitişik */
        .nd-panel-marker + div button[data-testid="baseButton-secondary"],
        .nd-panel-marker + div button[data-testid="baseButton-primary"] {
            min-height: 28px !important;
            height: 28px !important;
            padding: 0 8px !important;
            font-size: 12px !important;
            line-height: 1 !important;
            border-radius: 6px !important;
        }
        </style>
        <span class="nd-panel-marker" style="display:none"></span>
        """,
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        # Standart akordeon: kapalı ▶  /  açık ▼  — başta ve sonda aynı işlev
        _nd_ok = "▼" if _nd_ac else "▶"

        def _nd_panel_toggle_tiklandi():
            if st.session_state.get("nd_panel_acik", False):
                _nd_secimi_tamamen_sifirla()
            else:
                st.session_state["nd_panel_acik"] = True
                st.session_state["nd_aktif_place_id"] = None
                st.session_state["nd_view_nesil"] = int(st.session_state.get("nd_view_nesil", 0)) + 1
                for _k in list(st.session_state.keys()):
                    if str(_k).startswith("nd_duzenle_modu_"):
                        st.session_state[_k] = False
            st.rerun()

        _nd_h0, _nd_h1, _nd_h2 = st.columns((1, 20, 1))
        with _nd_h0:
            if st.button(_nd_ok, key="btn_nd_panel_toggle_sol", help="Aç / Kapat", use_container_width=True):
                _nd_panel_toggle_tiklandi()
        with _nd_h1:
            st.markdown(
                f"<div style='font-size:1.55rem; font-weight:700; line-height:1.3; padding:2px 0; text-align:left;'>{_nd_baslik}</div>",
                unsafe_allow_html=True,
            )
        with _nd_h2:
            if st.button(_nd_ok, key="btn_nd_panel_toggle_sag", help="Aç / Kapat", use_container_width=True):
                _nd_panel_toggle_tiklandi()

        if _nd_ac:
            if st.session_state.get("nd_islem_bildirim"):
                _nd_mesaj = st.session_state.pop("nd_islem_bildirim")
                st.markdown(
                    f"""
                    <style>
                    @keyframes ndBildirimKaybol {{
                        0%, 82% {{ opacity: 1; max-height: 80px; margin-bottom: 8px; padding: 10px 14px; }}
                        100% {{ opacity: 0; max-height: 0px; margin-bottom: 0px; padding: 0px 14px; overflow: hidden; }}
                    }}
                    .nd-oto-bildirim {{
                        animation: ndBildirimKaybol 8.5s forwards;
                        background-color: rgba(22, 163, 74, 0.22);
                        border: 1px solid rgba(34, 197, 94, 0.5);
                        color: #86EFAC;
                        border-radius: 8px;
                        font-size: 13.5px;
                        font-weight: 600;
                    }}
                    </style>
                    <div class="nd-oto-bildirim">{_nd_mesaj}</div>
                    """,
                    unsafe_allow_html=True
                )

            if not not_sekmeleri:
                ilk_pid = f"sabit_not_sekme_{int(time.time() * 1000)}"
                ilk_sekme_veri = {
                    "place_id": ilk_pid,
                    "firma_adi": "SABİT - NOT SEKMESİ",
                    "kategori_basligi": "Sabit",
                    "bolge": "Sabit",
                    "il": "Sabit",
                    "ilce": "Sabit",
                    "alt_klasor": "Sabit",
                    "telefon": "Yok",
                    "email": "Yok",
                    "adres": "Sabit",
                    "web_sitesi": "",
                    "enlem": None,
                    "boylam": None,
                    "durum": "SabitKonum",
                    "notlar": "[DEFTER_STIL:Segoe UI, sans-serif|16|False|#111827|#FEF9C3]\n"
                }
                res_ilk = supabase.table("firmalar").upsert([ilk_sekme_veri], on_conflict="place_id").execute()
                not_sekmeleri = res_ilk.data if res_ilk.data else [ilk_sekme_veri]


    # silinecek

            ust_bar_c1, ust_bar_c2 = st.columns((1.5, 4.5))
            if ust_bar_c1.button("➕ Yeni Not Ekle", use_container_width=True, key="btn_yeni_not_sekmesi"):
                mevcut_nolar = []
                for s_item in not_sekmeleri:
                    m_no = re.search(r"Yeni Not (\d+)", str(s_item.get("kategori_basligi") or ""))
                    if m_no:
                        mevcut_nolar.append(int(m_no.group(1)))
                yeni_no = (max(mevcut_nolar) + 1) if mevcut_nolar else (len(not_sekmeleri) + 1)
                kalici_ad = f"Yeni Not {yeni_no}"

                yeni_pid = f"sabit_not_sekme_{int(time.time() * 1000)}"
                yeni_sk_veri = {
                    "place_id": yeni_pid,
                    "firma_adi": "SABİT - NOT SEKMESİ",
                    "kategori_basligi": kalici_ad,
                    "bolge": "Sabit",
                    "il": "Sabit",
                    "ilce": "Sabit",
                    "alt_klasor": "Sabit",
                    "telefon": "Yok",
                    "email": "Yok",
                    "adres": "Sabit",
                    "web_sitesi": "",
                    "enlem": None,
                    "boylam": None,
                    "durum": "SabitKonum",
                    "notlar": "[DEFTER_STIL:Segoe UI, sans-serif|16|False|#111827|#FEF9C3]\n"
                }
                supabase.table("firmalar").upsert([yeni_sk_veri], on_conflict="place_id").execute()
                st.cache_data.clear()
                st.session_state["nd_panel_acik"] = True
                st.session_state["nd_aktif_place_id"] = yeni_pid
                st.rerun()


            arama_kelimesi = ust_bar_c2.text_input(
                "🔍 Notlarda Kelime Ara:",
                placeholder="🔍 Notlarda ara (örn: buluş) — eşleşen sekmeler sarı 🟡 ile işaretlenir...",
                label_visibility="collapsed",
                key="nd_arama_kutusu"
            ).strip()

            sekme_basliklari = []
            eslesen_sayisi = 0
            for idx_s, sk in enumerate(not_sekmeleri):
                ham_v = sk.get("notlar") or ""
                temiz_m = re.sub(r"^\[DEFTER_STIL:.*?\]\n?", "", ham_v, flags=re.DOTALL).strip()
                ilk_satir = temiz_m.split("\n")[0].strip() if temiz_m else ""
                kelimeler = ilk_satir.split()[:4]
                ozet_ad = " ".join(kelimeler)
                if len(ozet_ad) > 26:
                    ozet_ad = ozet_ad[:26] + "..."

                kayitli_sabit_ad = str(sk.get("kategori_basligi") or "").strip()
                if ozet_ad:
                    temel_baslik = ozet_ad
                elif kayitli_sabit_ad and kayitli_sabit_ad != "Sabit":
                    temel_baslik = kayitli_sabit_ad
                else:
                    temel_baslik = f"Yeni Not {idx_s + 1}"

                if arama_kelimesi and ascii_normalize(arama_kelimesi) in ascii_normalize(temel_baslik + " " + temiz_m):
                    eslesen_sayisi += 1
                    sekme_basliklari.append(f"🟡 {temel_baslik}")
                else:
                    sekme_basliklari.append(f"📄 {temel_baslik}")



                    # buraya kadar sil 

            if arama_kelimesi:
                if eslesen_sayisi > 0:
                    st.markdown(
                        f"<div style='background-color: rgba(250, 204, 21, 0.18); border: 1px solid #EAB308; color: #FDE047; padding: 6px 12px; border-radius: 6px; font-size: 14px; margin-bottom: 8px;'>"
                        f"🟡 <b>'{arama_kelimesi}'</b> kelimesi <b>{eslesen_sayisi}</b> not sekmesinde bulundu (başında 🟡 olan sekmelere tıklayın)."
                        f"</div>",
                        unsafe_allow_html=True
                    )
                else:
                    st.caption(f"ℹ️ '{arama_kelimesi}' kelimesi hiçbir notta bulunamadı.")

            place_id_listesi = [sk.get("place_id") for sk in not_sekmeleri]
            secili_pid_su_an = st.session_state.get("nd_aktif_place_id")
            if secili_pid_su_an not in place_id_listesi:
                secili_pid_su_an = None
                st.session_state["nd_aktif_place_id"] = None

            sutun_sayisi = 5
            for satir_baslangic in range(0, len(not_sekmeleri), sutun_sayisi):
                sekme_sutunlari = st.columns(sutun_sayisi)
                for s_offset in range(sutun_sayisi):
                    idx_btn = satir_baslangic + s_offset
                    if idx_btn < len(not_sekmeleri):
                        pid_btn = place_id_listesi[idx_btn]
                        aktif_mi = (pid_btn == secili_pid_su_an)
                        if sekme_sutunlari[s_offset].button(
                            sekme_basliklari[idx_btn],
                            key=f"btn_sekme_sec_{pid_btn}",
                            type="primary" if aktif_mi else "secondary",
                            use_container_width=True
                        ):
                            st.session_state["nd_panel_acik"] = True
                            st.session_state["nd_aktif_place_id"] = None if aktif_mi else pid_btn
                            st.rerun()

            if secili_pid_su_an is None:
                st.caption("👆 Açmak istediğiniz not sekmesine tıklayın.")
            else:
                secili_tab_idx = place_id_listesi.index(secili_pid_su_an)



                aktif_sk = not_sekmeleri[secili_tab_idx]
                sk_id = aktif_sk.get("id", secili_tab_idx)
                sk_place_id = aktif_sk.get("place_id")
                ham_defter_verisi = aktif_sk.get("notlar") or ""

                varsayilan_font = "Segoe UI, sans-serif"
                varsayilan_boyut = 16
                varsayilan_kalin = False
                varsayilan_yazi_renk = "#111827"
                varsayilan_arka_renk = "#FEF9C3"
                temiz_defter_metni = ham_defter_verisi

                stil_eslesme = re.match(r"^\[DEFTER_STIL:(.*?)\|(.*?)\|(.*?)\|(.*?)\|(.*?)\]\n?(.*)$", ham_defter_verisi, flags=re.DOTALL)
                if stil_eslesme:
                    varsayilan_font = stil_eslesme.group(1)
                    varsayilan_boyut = int(stil_eslesme.group(2))
                    varsayilan_kalin = (stil_eslesme.group(3) == "True")
                    varsayilan_yazi_renk = stil_eslesme.group(4)
                    varsayilan_arka_renk = stil_eslesme.group(5)
                    temiz_defter_metni = stil_eslesme.group(6)

                font_secenekleri = ["Segoe UI, sans-serif", "Arial, sans-serif", "Georgia, serif", "Courier New, monospace", "Tahoma, sans-serif", "Verdana, sans-serif"]
                font_idx = font_secenekleri.index(varsayilan_font) if varsayilan_font in font_secenekleri else 0

                duzenleme_key = f"nd_duzenle_modu_{sk_id}"
                if duzenleme_key not in st.session_state:
                    st.session_state[duzenleme_key] = (not bool(temiz_defter_metni.strip()))

                ust_ic_c0, ust_ic_c1, ust_ic_c2, ust_ic_c3 = st.columns((1.15, 3.4, 1.0, 1.1))
                with ust_ic_c0:
                    if st.button("✖️ Listeye Dön", key=f"btn_nd_listeye_don_{sk_id}", use_container_width=True, help="Seçimi kaldır, hiçbir not seçili olmasın"):
                        st.session_state["nd_panel_acik"] = True  # çekmece açık kalsın
                        st.session_state["nd_aktif_place_id"] = None
                        st.session_state["nd_view_nesil"] = int(st.session_state.get("nd_view_nesil", 0)) + 1
                        for _k in list(st.session_state.keys()):
                            if str(_k).startswith("nd_duzenle_modu_"):
                                st.session_state[_k] = False
                        st.rerun()
                ust_ic_c1.markdown(f"**{sekme_basliklari[secili_tab_idx]}**")

                with ust_ic_c2:
                    if not st.session_state[duzenleme_key]:
                        if st.button("✏️ Düzenle", key=f"btn_nd_duzenle_{sk_id}", use_container_width=True):
                            st.session_state["nd_panel_acik"] = True
                            st.session_state[duzenleme_key] = True
                            st.rerun()

                with ust_ic_c3:
                    if len(not_sekmeleri) > 1:
                        if st.button("❌ Sekmeyi Sil", key=f"btn_sil_sk_{sk_id}", use_container_width=True):
                            st.session_state["nd_panel_acik"] = True
                            hedef_pid = not_sekmeleri[secili_tab_idx + 1].get("place_id") if secili_tab_idx + 1 < len(not_sekmeleri) else not_sekmeleri[secili_tab_idx - 1].get("place_id")
                            not_defteri_sil_onay(sk_id, sekme_basliklari[secili_tab_idx], hedef_pid)
                if st.session_state[duzenleme_key]:
                    st_c1, st_c2, st_c3, st_c4, st_c5 = st.columns((2.2, 1.3, 1.2, 1.1, 1.1))
                    sec_font = st_c1.selectbox("🔤 Font Çeşidi:", font_secenekleri, index=font_idx, key=f"nd_font_{sk_id}")
                    sec_boyut = st_c2.number_input("📏 Boyut (px):", min_value=12, max_value=32, value=varsayilan_boyut, step=1, key=f"nd_boyut_{sk_id}")
                    sec_kalin = st_c3.checkbox("🅱️ Kalın Yazı", value=varsayilan_kalin, key=f"nd_kalin_{sk_id}")
                    sec_yazi_renk = st_c4.color_picker("🎨 Yazı Rengi:", value=varsayilan_yazi_renk, key=f"nd_yazi_renk_{sk_id}")
                    sec_arka_renk = st_c5.color_picker("🖍️ Arka Plan:", value=varsayilan_arka_renk, key=f"nd_arka_renk_{sk_id}")

                    yazma_kalinlik = "bold" if sec_kalin else "normal"
                    st.markdown(
                        f"""
                        <style>
                        textarea[aria-label="Ana Sayfa Not Alanı {sk_id}"] {{
                            resize: vertical !important;
                            min-height: 80px !important;

                            background-color: {sec_arka_renk} !important;
                            color: {sec_yazi_renk} !important;
                            caret-color: {sec_yazi_renk} !important;
                            font-family: {sec_font} !important;
                            font-size: {sec_boyut}px !important;
                            font-weight: {yazma_kalinlik} !important;
                            line-height: 1.6 !important;
                            border-radius: 10px !important;
                            padding: 16px !important;
                        }}
                        </style>
                        """,
                        unsafe_allow_html=True
                    )

                    _nd_nesil = st.session_state.get("nd_view_nesil", 0)
                    girilen_defter_notu = st.text_area(
                        f"Ana Sayfa Not Alanı {sk_id}",
                        value=temiz_defter_metni,
                        height=80,
                        label_visibility="collapsed",
                        placeholder="Buraya notlarınızı ve tıklanabilir linklerinizi (örn: https://google.com) yazın...",
                        key=f"nd_text_area_{sk_id}_{_nd_nesil}"
                    )

                    btn_k1, btn_k2 = st.columns((4, 1))
                    if btn_k1.button("💾 Kaydet ve Görünüme Dön", type="primary", use_container_width=True, key=f"btn_nd_kaydet_{sk_id}"):
                        stil_etiketi = f"[DEFTER_STIL:{sec_font}|{sec_boyut}|{sec_kalin}|{sec_yazi_renk}|{sec_arka_renk}]\n"
                        yeni_tam_icerik = stil_etiketi + girilen_defter_notu
                        veri_nd = {
                            "place_id": sk_place_id,
                            "firma_adi": "SABİT - NOT SEKMESİ",
                            "kategori_basligi": aktif_sk.get("kategori_basligi") or "Sabit",
                            "bolge": "Sabit",
                            "il": "Sabit",
                            "ilce": "Sabit",
                            "alt_klasor": "Sabit",
                            "telefon": "Yok",
                            "email": "Yok",
                            "adres": "Sabit",
                            "web_sitesi": "",
                            "enlem": None,
                            "boylam": None,
                            "durum": "SabitKonum",
                            "notlar": yeni_tam_icerik
                        }
                        supabase.table("firmalar").upsert([veri_nd], on_conflict="place_id").execute()
                        st.cache_data.clear()
                        st.session_state["nd_panel_acik"] = True
                        st.session_state["nd_aktif_place_id"] = sk_place_id
                        st.session_state[duzenleme_key] = False
                        st.rerun()

                    if temiz_defter_metni.strip():
                        if btn_k2.button("✖️ İptal", use_container_width=True, key=f"btn_nd_iptal_{sk_id}"):
                            st.session_state["nd_panel_acik"] = True
                            st.session_state[duzenleme_key] = False
                            st.rerun()
                else:
                    kacirilmis_metin = temiz_defter_metni.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    linkli_html = re.sub(
                        r"(https?://[^\s<]+|www\.[^\s<]+)",
                        lambda m: f'<a href="{m.group(0) if m.group(0).startswith("http") else "http://" + m.group(0)}" target="_blank" style="color: #2563eb; text-decoration: underline; font-weight: bold;">{m.group(0)}</a>',
                        kacirilmis_metin
                    ).replace("\n", "<br>")

                    if arama_kelimesi:
                        linkli_html = re.sub(
                            f"({re.escape(arama_kelimesi)})",
                            r"<mark style='background-color: #FACC15; color: #111827; padding: 1px 4px; border-radius: 3px;'>\1</mark>",
                            linkli_html,
                            flags=re.IGNORECASE
                        )

                    kalinlik_css = "bold" if varsayilan_kalin else "normal"
                    st.markdown(
                        f"""
                        <div class="nd-okuma-kutusu" style="
                            background-color: {varsayilan_arka_renk};
                            color: {varsayilan_yazi_renk};
                            font-family: {varsayilan_font};
                            font-size: {varsayilan_boyut}px;
                            font-weight: {kalinlik_css};
                            padding: 18px 20px;
                            border-radius: 10px;
                            border: 1px solid rgba(255,255,255,0.15);
                            line-height: 1.6;
                            word-wrap: break-word;
                            height: 80px;
                            min-height: 80px;
                            max-height: 900px;
                            overflow-y: auto;
                            resize: vertical;
                        " data-nd-nesil="{st.session_state.get('nd_view_nesil', 0)}">
                            {linkli_html}
                        </div>
                        """,
                        unsafe_allow_html=True
                    )



elif st.session_state["aktif_ekran"] == "arama":



    st.markdown("#### 🔍 Akıllı İl / İlçe / Semt ve Sektör Bazlı Firma Keşfi")

    c1, c2, c3, c4 = st.columns((2, 2, 2, 2))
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
        secilen_semt = st.selectbox(semt_etiketi, ["Tüm Semtler"] + semt_listesi)
    with c4:
        hazir_sektorler = ["Tümü (Genel)", "Tekstil", "Plastik", "Makine", "Metal & Çelik", "Lojistik", "Otomotiv", "Gıda", "Kimya", "İnşaat", "Yazılım", "Diğer (Manuel Yaz)"]
        secilen_sektor = st.selectbox("4. Sektör Seçin:", hazir_sektorler)
        if secilen_sektor == "Diğer (Manuel Yaz)":
            secilen_sektor = st.text_input("Sektör Adını Yazın:", placeholder="Örn: Ambalaj, Mobilya")

    ozel_anahtar_kelime = st.text_input("🎯 Özel Arama Anahtar Kelimesi veya İşletme Adı (İsteğe Bağlı):", placeholder="Örn: otomasyon, kalıp, makine...")

    if not girilen_il:
        hedef_bolge = ""
    elif secilen_ilce.startswith("Tüm İlçeler"):
        hedef_bolge = girilen_il
    elif secilen_semt != "Tüm Semtler":
        hedef_bolge = f"{secilen_semt} {secilen_ilce} {girilen_il}"
    else:
        hedef_bolge = f"{secilen_ilce} {girilen_il}"

    col_opt1, col_opt2, col_opt3 = st.columns((2.5, 1.5, 1.5))
    with col_opt1:
        arama_modu = st.radio("⚙️ Serper Arama Modu:", ["⚡ Hızlı Arama", "🐢 Yavaş Arama (Dengeli)", "🚀 Süper Derin (A-Z & 0-9 + OSM + Yandex)"], index=2, horizontal=True)
    with col_opt2:
        st.write("")
        semt_adres_sarti = st.checkbox("📍 Adreste Mahalle Adı Yazsın", value=False)
    with col_opt3:
        st.write("")
        email_tara = st.checkbox("✉️ Web Sitelerinden E-posta Tara", value=False)

    if girilen_il:
        if st.button("🤖 Bölgedeki OSB ve Sanayi Sitelerini Öner"):
            with st.spinner("Sanayi bölgeleri taranıyor..."):
                ok_o, cevap_o = gemini_ile_yanit_uret(f"Türkiye '{hedef_bolge}' bölgesindeki OSB, sanayi siteleri ve '{hedef_bolge} OSB Dışı' seçeneğini sadece virgülle ayırarak yaz.")
                st.session_state["sanayi_onerileri"] = [x.strip() for x in cevap_o.split(",") if x.strip()] if ok_o else [f"{hedef_bolge} OSB", f"{hedef_bolge} OSB Dışı"]

    oneriler = st.session_state.get("sanayi_onerileri", [])
    secilen_sanayi = st.radio("5. Sanayi Bölgesi / Alt Filtre Seçin:", ["Tümü"] + oneriler, horizontal=True) if oneriler else ""

    ara_tiklandi = st.button("🔍 Firmaları Ara (Serper + Haritalar)", type="primary")

    st.divider()
    ai_col1, ai_col2, ai_col3 = st.columns((2.2, 2, 1.8))
    with ai_col1:

         secilen_ai_model = st.selectbox(
            "🤖 AI Arama Modeli:",
            [
                "Groq Llama 3.3 70B (Ultra Hızlı - Ücretsiz)",
                "ChatGPT / OpenAI GPT-OSS (Ücretsiz - OpenRouter)",
                "Mistral AI Small 3.1 (Ücretsiz - OpenRouter)",
                "Google Gemma 3 27B (Ücretsiz - OpenRouter)",
                "Google Gemini (Ücretsiz - Mevcut Anahtar)",
                "DeepSeek (Ücretsiz - OpenRouter)",
                "Meta Llama 3.3 70B (Ücretsiz - OpenRouter)",
                "Qwen 2.5 72B (Ücretsiz - OpenRouter)",
                "Kimi / Moonshot (Ücretsiz - OpenRouter)"
            ]
        )





    with ai_col2:
        ai_derinlik = st.radio("AI Tarama Derinliği:", ["🔥 Derin (10 Sektör Kolu)", "🚀 Çok Derin (Sektörler + Mahalleler)"], horizontal=True)
    with ai_col3:
        st.write("")
        ai_ara_tiklandi = st.button("🧠 AI ile Derin Ara (Serper Harcamaz)", type="secondary", use_container_width=True)

    sonuc_konteyneri = st.empty()
# 11. PARÇA
    if ara_tiklandi or ai_ara_tiklandi:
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

            if ai_ara_tiklandi:
                kendi_hizmet_ozet = mevcut_hizmet_metni if mevcut_hizmet_metni else "Buluş Otomasyon - Endüstriyel Elektronik Tamiri, PLC ve Yeni Otomasyon Projeleri"
                ilerleme = st.progress(0.0, text=f"{secilen_ai_model} ile derin firma taraması başlatılıyor...")
                bulunanlar = ai_ile_derin_firma_kesfet(girilen_il, "" if secilen_ilce.startswith("Tüm İlçeler") else secilen_ilce, "" if secilen_semt == "Tüm Semtler" else secilen_semt, secilen_sektor, ek_kelime, kendi_hizmet_ozet, secilen_ai_model, ai_derinlik, alt_semtler_havuzu, ilerleme)
                ilerleme.empty()
            else:
                ilerleme = st.progress(0.0, text=f"'{aranacak_yer}' için tarama başlatıldı...")
                bulunanlar = derin_firma_ara(aranacak_yer, sektor_sorgu, arama_modu=arama_modu, alt_semtler=alt_semtler_havuzu, ilerleme_cubugu=ilerleme, il_adi=girilen_il, ilce_adi="" if secilen_ilce.startswith("Tüm İlçeler") else secilen_ilce, semt_adi="" if secilen_semt == "Tüm Semtler" else secilen_semt, ozel_kelime=ek_kelime)
                ilerleme.empty()

            kayitli_idler = {item["place_id"] for item in supabase.table("firmalar").select("place_id").execute().data}
            islenmis_liste = []
            gorulen_telefonlar = set()
            gorulen_cekirdek_isimler = set()

            # buradan
            for yer in bulunanlar:
                adres = yer.get("address", "Yok")
                firma_adi = yer.get("title", "")
                norm_adr = ascii_normalize(adres)
                ozel_eslesme_mi = yer.get("ozel_eslesme", False)

                
                if ai_ara_tiklandi:
                    gecerli_mi = True
                    tespit_ilce = secilen_ilce if not secilen_ilce.startswith("Tüm İlçeler") else "Merkez"
                else:
                    gecerli_mi, tespit_ilce = esnek_bolge_dogrula(adres, firma_adi, girilen_il, secilen_ilce, secilen_semt, semt_listesi, ozel_eslesme=ozel_eslesme_mi)
                if not gecerli_mi:
                    continue




                if not ai_ara_tiklandi and semt_adres_sarti and secilen_semt != "Tüm Semtler" and ascii_normalize(secilen_semt) not in norm_adr:
                    continue
                

                tel_ham = yer.get("phoneNumber", "Yok")
                tel_rakamlar = re.sub(r"\D", "", str(tel_ham))[-10:]
                temiz_ad = re.sub(r"\(.*?\)|\[.*?\]|@.*", "", firma_adi).split(",")[0].split("-")[0]
                cekirdek_ad = ascii_normalize(temiz_ad)[:22]

                if not ai_ara_tiklandi:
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
                web = yer.get("website", "")
                email = (web_sitesinden_email_bul(web) if email_tara else "Taranmadı") if web else "Web Sitesi Yok"
                islenmis_liste.append({
                    "Kaydet": not zaten_kayitli,
                    "Durum": "🔴 KAYITLI" if zaten_kayitli else "🟢 YENİ",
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
            st.session_state["son_secilen_il"] = girilen_il
            st.session_state["son_secilen_ilce"] = secilen_ilce if not secilen_ilce.startswith("Tüm İlçeler") else ""
            st.session_state["son_secilen_semt"] = secilen_semt if secilen_semt != "Tüm Semtler" else ""
# 12. PARÇA
    with sonuc_konteyneri.container():
        if st.session_state.get("arama_yapildi_mi") and not st.session_state.get("arama_sonuclari"):
            st.error("❌ **0 Sonuç Bulundu:** Seçtiğiniz kriterlere uygun bir işletme tespit edilemedi.")
            api_notu = st.session_state.get("son_api_durumu", "")
            if api_notu and api_notu != "OK":
                st.warning(f"⚠️ **API Teşhis Raporu:** {api_notu}")

        elif st.session_state.get("arama_sonuclari"):
            tum_sonuclar = st.session_state["arama_sonuclari"]
            arama_ici_filtre = st.text_input("🔎 Bulunan Sonuçlar İçinde Kelime Ara:", placeholder="Firma adı veya adres içinde anlık süzer...", key="bulunan_sonuc_filtre")
            if arama_ici_filtre.strip():
                aranan_norm = ascii_normalize(arama_ici_filtre)
                filtreli_indeksler = [i for i, x in enumerate(tum_sonuclar) if aranan_norm in ascii_normalize(f"{x['Firma Adı']} {x['Adres']} {x['Telefon']}")]
                gosterilen_sonuclar = [tum_sonuclar[i] for i in filtreli_indeksler]
            else:
                filtreli_indeksler = list(range(len(tum_sonuclar)))
                gosterilen_sonuclar = tum_sonuclar

            if st.button("🤖 AI ile Hizmetlerime Uygun Olmayanları Ele (Kotadan Harcamaz)", type="secondary"):
                with st.spinner("Yapay zeka firma profilinize göre uygun olmayanları eliyor..."):
                    kendi_tanitim = mevcut_hizmet_metni if mevcut_hizmet_metni else "Endüstriyel otomasyon, makine ve elektronik bakım onarım hizmetleri."
                    elendi_sayac = 0
                    for bas in range(0, len(tum_sonuclar), 50):
                        bit = min(bas + 50, len(tum_sonuclar))
                        toplu_metin = "\n".join([f"{idx}: {tum_sonuclar[idx]['Firma Adı']} | {tum_sonuclar[idx]['Adres']}" for idx in range(bas, bit)])
                        eleme_prompt = f"BENİM FİRMAM:\n{kendi_tanitim}\n\nAşağıdaki işletmeleri SADECE isim ve adresine bakarak incele. Benim hizmetlerime ihtiyacı olma ihtimali BULUNMAYAN işletmelerin numaralarını virgülle yaz (Örn: 1, 4). Yoksa YOK yaz.\n\n{toplu_metin}"
                        ok_el, elenen_cevap = gemini_ile_yanit_uret(eleme_prompt)
                        if ok_el:
                            for s in re.findall(r"\d+", elenen_cevap):
                                e_idx = int(s)
                                if bas <= e_idx < bit:
                                    st.session_state["arama_sonuclari"][e_idx]["Kaydet"] = False
                                    st.session_state["arama_sonuclari"][e_idx]["Durum"] = "⚪ AI ELEDİ"
                                    elendi_sayac += 1
                    st.success(f"🤖 AI Ön Eleme Tamamlandı: **{elendi_sayac}** uygun olmayan işletmenin kayıt tiki kaldırıldı!")
                    time.sleep(0.8)
                    st.rerun()

            yeni_sayisi = len([x for x in gosterilen_sonuclar if "YENİ" in x["Durum"]])
            st.info(f"Listelenen: **{len(gosterilen_sonuclar)}** / Toplam: **{len(tum_sonuclar)}** (**{yeni_sayisi}** yeni).")
# 13. PARÇA
            if gosterilen_sonuclar:
                df = pd.DataFrame(gosterilen_sonuclar)
                duzenlenen_df = st.data_editor(df.drop(columns=["place_id", "enlem", "boylam"]), use_container_width=True, hide_index=True)

                # Sol menüde seçili il ve ilçe altında gerçekten kayıtlı olan alt klasörleri süz
                aktif_arama_il = st.session_state.get("son_secilen_il", girilen_il)
                aktif_arama_ilce = st.session_state.get("son_secilen_ilce", "")
                sol_menu_alt_klasorler = sorted(list(set(
                    (k.get("alt_klasor") or "Genel").strip()
                    for k in tum_kayitlar
                    if k.get("durum") == "Kaydedildi"
                    and k.get("il") == aktif_arama_il
                    and (not aktif_arama_ilce or k.get("ilce") == aktif_arama_ilce)
                )))
                if "Genel" not in sol_menu_alt_klasorler:
                    sol_menu_alt_klasorler.insert(0, "Genel")

                if "gecici_yeni_alt_klasorler" not in st.session_state:
                    st.session_state["gecici_yeni_alt_klasorler"] = []
                for ek_ak in st.session_state["gecici_yeni_alt_klasorler"]:
                    if ek_ak not in sol_menu_alt_klasorler:
                        sol_menu_alt_klasorler.append(ek_ak)

                k_col1, k_col2, k_col3 = st.columns((2.2, 2, 1.3))
                with k_col1:
                    varsayilan_idx = 0
                    if st.session_state.get("son_olusan_alt_klasor") in sol_menu_alt_klasorler:
                        varsayilan_idx = sol_menu_alt_klasorler.index(st.session_state["son_olusan_alt_klasor"])
                    secilen_hedef_klasor = st.selectbox("📂 Kaydedilecek Alt Klasör (Sol Menüdekiler):", sol_menu_alt_klasorler, index=varsayilan_idx, key="arama_ak_sec")
                with k_col2:
                    yeni_ak_girisi = st.text_input("Yeni Alt Klasör Adı Oluştur:", placeholder="Örn: Tuzla Otomasyoncular", key="arama_ak_yeni_inp")
                with k_col3:
                    st.write("")
                    if st.button("➕ Alt Klasörü Ekle", use_container_width=True):
                        if yeni_ak_girisi.strip():
                            yeni_ad_temiz = yeni_ak_girisi.strip()
                            if yeni_ad_temiz not in st.session_state["gecici_yeni_alt_klasorler"]:
                                st.session_state["gecici_yeni_alt_klasorler"].append(yeni_ad_temiz)
                            st.session_state["son_olusan_alt_klasor"] = yeni_ad_temiz
                            st.rerun()

                if st.button("💾 Seçili Yeni Firmaları Klasöre Kaydet", type="primary"):
                    kayit_klasor_adi = secilen_hedef_klasor.strip() or "Genel"
                    toplu_veriler = []
                    secili_indeksler = []
                    for tablo_idx, row in duzenlenen_df.iterrows():
                        o_idx = filtreli_indeksler[tablo_idx]
                        orijinal = tum_sonuclar[o_idx]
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
                            secili_indeksler.append(o_idx)
                    if toplu_veriler:
                        supabase.table("firmalar").upsert(toplu_veriler, on_conflict="place_id", ignore_duplicates=True).execute()
                        for i_o in secili_indeksler:
                            st.session_state["arama_sonuclari"][i_o]["Durum"] = "🔴 KAYITLI"
                            st.session_state["arama_sonuclari"][i_o]["Kaydet"] = False
                        st.success(f"{len(toplu_veriler)} firma '{kayit_klasor_adi}' klasörüne kaydedildi!")
                        time.sleep(0.8)
                        st.rerun()
                    else:
                        st.warning("Kaydedilecek seçili yeni firma bulunamadı.")

elif st.session_state["aktif_ekran"] == "firma_ekle":
    st.markdown(
        """
        <div style="display: flex; align-items: center; gap: 10px; background: rgba(30, 41, 59, 0.65); border-left: 4px solid #00E5FF; padding: 10px 16px; border-radius: 0 8px 8px 0; margin-bottom: 14px;">
            <span style="font-size: 20px; font-weight: 700; color: #F8FAFC; font-family: 'Segoe UI', sans-serif;">
                ➕ Yeni Firma Kaydı Oluştur
            </span>
        </div>
        """,
        unsafe_allow_html=True
    )

    ust_kl_secenekler_bag = {
        "CalistigimizFirmalar": "⭐ Çalıştığımız Firmalar",
        "Kaydedildi": "📁 Kayıtlı Firmalar",
        "Görüşüldü": "🤝 Görüşülen Firmalar"
    }
    for okl_b in ozel_ana_klasorler:
        if okl_b != "CalistigimizFirmalar":
            ust_kl_secenekler_bag[okl_b] = f"🗂️ {okl_b}"

    ust_kl_kodlari_bag = list(ust_kl_secenekler_bag.keys())
    tum_iller_bag = sorted(list(TR_SEHIRLER.keys()))
    varsayilan_il_bag_idx = tum_iller_bag.index("İstanbul") if "İstanbul" in tum_iller_bag else 0

    b_c1, b_c2, b_c3, b_c4 = st.columns((1.6, 1.3, 1.3, 1.5))
    bag_ust_kl = b_c1.selectbox(
        "📂 Hedef Üst Klasör*:",
        ust_kl_kodlari_bag,
        index=0,
        format_func=lambda x: ust_kl_secenekler_bag.get(x, x),
        key="bag_fe_ust_kl"
    )
    bag_il = b_c2.selectbox("🏙️ Şehir (İl)*:", tum_iller_bag, index=varsayilan_il_bag_idx, key="bag_fe_il")
    ilce_list_bag = TR_SEHIRLER.get(bag_il, ["Merkez"])
    bag_ilce = b_c3.selectbox("📍 İlçe*:", ilce_list_bag, index=0, key=f"bag_fe_ilce_{bag_il}")

    mevcut_ak_bag = sorted(list(set(
        (k.get("alt_klasor") or "Genel").strip()
        for k in tum_kayitlar
        if k.get("durum") == bag_ust_kl and k.get("il") == bag_il and k.get("ilce") == bag_ilce
    )))
    if "Genel" not in mevcut_ak_bag:
        mevcut_ak_bag.insert(0, "Genel")
    bag_ak_sec = b_c4.selectbox("🏷️ Mevcut Alt Klasör:", mevcut_ak_bag, index=0, key=f"bag_fe_ak_{bag_ust_kl}_{bag_il}_{bag_ilce}")

    b_ad1, b_ad2 = st.columns((2.4, 1.6))
    bag_firma_adi = b_ad1.text_input("🏢 Firma Unvanı / Adı*:", placeholder="Örn: Özkan Makina Otomasyon Ltd. Şti.", key="bag_fe_ad")
    bag_yeni_ak = b_ad2.text_input("🆕 Veya Yeni Alt Klasör Adı Yazın:", placeholder="Boş bırakırsanız seçili alt klasöre gider", key="bag_fe_yeni_ak")

    b_i1, b_i2, b_i3 = st.columns((1.3, 1.4, 1.5))
    bag_tel = b_i1.text_input("📞 Firma Telefonu:", placeholder="Örn: 0216 393 00 00", key="bag_fe_tel")
    bag_email = b_i2.text_input("✉️ Firma E-Postası:", placeholder="Örn: info@firma.com", key="bag_fe_mail")
    bag_web = b_i3.text_input("🌐 Web Sitesi:", placeholder="Örn: https://firma.com", key="bag_fe_web")

    bag_adres = st.text_input("🗺️ Açık Adres (Rota haritası konumu otomatik bulunur):", placeholder="Örn: Aydınlı Mah. Birlik OSB 2. Sok. No:14 Tuzla / İstanbul", key="bag_fe_adr")


    if "bag_fe_yetkililer" not in st.session_state:
        st.session_state["bag_fe_yetkililer"] = []

    with st.expander(f"👤 Yetkili Kişiler ({len(st.session_state['bag_fe_yetkililer'])} Kişi) & İlk Not", expanded=True):
        if st.session_state["bag_fe_yetkililer"]:
            for idx_by, by_obj in enumerate(st.session_state["bag_fe_yetkililer"]):
                bc1, bc2 = st.columns((5.0, 0.8))
                bc1.markdown(f"✅ **{by_obj.get('ad', '')}** — {by_obj.get('unvan') or '-'} | 📞 {by_obj.get('tel') or '-'} | ✉️ {by_obj.get('email') or '-'}")
                if bc2.button("🗑️ Sil", key=f"del_bag_y_{idx_by}", use_container_width=True):
                    st.session_state["bag_fe_yetkililer"].pop(idx_by)
                    st.rerun()
            st.divider()

        byk1, byk2, byk3, byk4, byk5 = st.columns((1.4, 1.2, 1.1, 1.3, 1.1))
        bag_y_ad = byk1.text_input("Yetkili Adı Soyadı:", placeholder="Örn: Mehmet Kaya", key="bag_fe_yad")
        bag_y_unvan = byk2.text_input("Ünvanı:", placeholder="Örn: Bakım Müdürü", key="bag_fe_yunv")
        bag_y_tel = byk3.text_input("Cep Tel:", placeholder="0532...", key="bag_fe_ytel")
        bag_y_mail = byk4.text_input("E-Posta:", placeholder="mehmet@...", key="bag_fe_ymail")
        with byk5:
            st.write("")
            if st.button("➕ Ekle", key="btn_bag_y_ekle", use_container_width=True):
                if bag_y_ad.strip():
                    st.session_state["bag_fe_yetkililer"].append({
                        "ad": bag_y_ad.strip(),
                        "unvan": bag_y_unvan.strip(),
                        "tel": bag_y_tel.strip(),
                        "email": bag_y_mail.strip()
                    })
                    for k_clr in ("bag_fe_yad", "bag_fe_yunv", "bag_fe_ytel", "bag_fe_ymail"):
                        st.session_state.pop(k_clr, None)
                    st.rerun()

        bag_ilk_not = st.text_area("📝 İlk Görüşme / Firma Notu:", height=90, key="bag_fe_not")

    if st.button("💾 Firmayı Seçili Klasöre Kaydet", type="primary", use_container_width=True, key="btn_bag_fe_kaydet"):
        if not bag_firma_adi.strip():
            st.warning("⚠️ Lütfen Firma Unvanı alanını doldurun.")
        else:
            hedef_ak_bag_son = bag_yeni_ak.strip() if bag_yeni_ak.strip() else bag_ak_sec
            lat_bag, lon_bag = None, None
            bul_bag = tekil_harita_sorgusu(f"{bag_firma_adi.strip()} {bag_adres.strip()} {bag_ilce} {bag_il}".strip())
            if bul_bag and bul_bag[0].get("latitude"):
                lat_bag, lon_bag = bul_bag[0].get("latitude"), bul_bag[0].get("longitude")

            yetkili_paket_bag = list(st.session_state.get("bag_fe_yetkililer", []))
            if bag_y_ad.strip():
                yetkili_paket_bag.append({
                    "ad": bag_y_ad.strip(),
                    "unvan": bag_y_unvan.strip(),
                    "tel": bag_y_tel.strip(),
                    "email": bag_y_mail.strip()
                })

            yeni_bag_veri = {
                "place_id": f"manuel_{ascii_normalize(bag_firma_adi)}_{ascii_normalize(bag_ilce)}_{int(time.time())}",
                "firma_adi": bag_firma_adi.strip(),
                "kategori_basligi": bag_il,
                "bolge": bag_ilce,
                "il": bag_il,
                "ilce": bag_ilce,
                "alt_klasor": hedef_ak_bag_son,
                "telefon": bag_tel.strip() or "Yok",
                "email": bag_email.strip() or "Yok",
                "adres": bag_adres.strip() or f"{bag_ilce}/{bag_il}",
                "web_sitesi": bag_web.strip(),
                "enlem": lat_bag,
                "boylam": lon_bag,
                "durum": bag_ust_kl,
                "notlar": yetkililerle_not_birlestir(yetkili_paket_bag, bag_ilk_not.strip())
            }
            supabase.table("firmalar").upsert([yeni_bag_veri], on_conflict="place_id").execute()
            st.session_state["bag_fe_yetkililer"] = []
            st.cache_data.clear()
            st.success(f"✅ '{bag_firma_adi.strip()}' kaydedildi!")
            time.sleep(0.7)
            st.rerun()


    st.divider()
    with st.expander("✏️ Kayıtlı Bir Firmayı Seç & Bilgilerini / Yetkililerini Düzenle", expanded=False):
        duzenlenecek_havuz = [
            k for k in tum_kayitlar
            if k.get("durum") not in ("SabitKonum", "AlarmAjanda", "SunumArsiv", "TeklifArsiv") and k.get("firma_adi")
        ]
        if not duzenlenecek_havuz:
            st.info("Düzenlenecek kayıtlı firma bulunamadı.")
        else:
            duz_secenekler = [
                f"{f.get('firma_adi')} ({f.get('il', '')}/{f.get('ilce', '')} • {ust_kl_secenekler_bag.get(f.get('durum'), f.get('durum'))})"
                for f in duzenlenecek_havuz
            ]
            sec_duz_lbl = st.selectbox("🔍 Düzenlenecek Firmayı Seçin:", duz_secenekler, key="bag_duz_firma_sec")
            duz_f_obj = duzenlenecek_havuz[duz_secenekler.index(sec_duz_lbl)]
            df_id = duz_f_obj["id"]
            duz_yetkililer, duz_temiz_not = nottan_yetkilileri_ayir(duz_f_obj.get("notlar"))

            d_ust_idx = ust_kl_kodlari_bag.index(duz_f_obj.get("durum")) if duz_f_obj.get("durum") in ust_kl_kodlari_bag else 0
            dc1, dc2, dc3, dc4 = st.columns((1.5, 1.3, 1.3, 1.4))
            d_ust = dc1.selectbox("📂 Üst Klasör:", ust_kl_kodlari_bag, index=d_ust_idx, format_func=lambda x: ust_kl_secenekler_bag.get(x, x), key=f"bag_d_ust_{df_id}")
            d_il = dc2.text_input("🏙️ İl:", value=duz_f_obj.get("il", ""), key=f"bag_d_il_{df_id}")
            d_ilce = dc3.text_input("📍 İlçe:", value=duz_f_obj.get("ilce", ""), key=f"bag_d_ilce_{df_id}")
            d_ak = dc4.text_input("🏷️ Alt Klasör:", value=duz_f_obj.get("alt_klasor") or "Genel", key=f"bag_d_ak_{df_id}")

            da1, da2 = st.columns((2.2, 1.8))
            d_ad = da1.text_input("🏢 Firma Adı:", value=duz_f_obj.get("firma_adi", ""), key=f"bag_d_ad_{df_id}")
            d_web = da2.text_input("🌐 Web Sitesi:", value=duz_f_obj.get("web_sitesi", ""), key=f"bag_d_web_{df_id}")

            di1, di2 = st.columns((1.2, 2.8))
            d_tel = di1.text_input("📞 Telefon:", value=duz_f_obj.get("telefon", ""), key=f"bag_d_tel_{df_id}")
            d_mail = di2.text_input("✉️ E-Posta:", value=duz_f_obj.get("email", ""), key=f"bag_d_mail_{df_id}")
            d_adr = st.text_input("🗺️ Açık Adres:", value=duz_f_obj.get("adres", ""), key=f"bag_d_adr_{df_id}")
            d_not = st.text_area("📝 Görüşme Notu:", value=duz_temiz_not, height=85, key=f"bag_d_not_{df_id}")

            st.markdown("**👤 Kayıtlı Yetkili Kişiler:**")
            for y_i, y_o in enumerate(duz_yetkililer):
                yc_a, yc_b = st.columns((4.8, 0.8))
                yc_a.markdown(f"• **{y_o.get('ad', '')}** ({y_o.get('unvan') or '-'}) | 📞 {y_o.get('tel') or '-'} | ✉️ {y_o.get('email') or '-'}")
                if yc_b.button("🗑️ Sil", key=f"bag_d_y_sil_{df_id}_{y_i}", use_container_width=True):
                    yeni_yl = [x for ix, x in enumerate(duz_yetkililer) if ix != y_i]
                    supabase.table("firmalar").update({"notlar": yetkililerle_not_birlestir(yeni_yl, d_not)}).eq("id", df_id).execute()
                    st.cache_data.clear()
                    st.rerun()

            ny1, ny2, ny3, ny4, ny5 = st.columns((1.4, 1.2, 1.1, 1.3, 1.1))
            ny_ad = ny1.text_input("Yeni Yetkili Adı:", key=f"bag_d_ny_ad_{df_id}")
            ny_unv = ny2.text_input("Ünvanı:", key=f"bag_d_ny_unv_{df_id}")
            ny_tel = ny3.text_input("Cep Tel:", key=f"bag_d_ny_tel_{df_id}")
            ny_mail = ny4.text_input("E-Posta:", key=f"bag_d_ny_mail_{df_id}")
            with ny5:
                st.write("")
                if st.button("➕ Yetkili Ekle", key=f"bag_d_ny_btn_{df_id}", use_container_width=True):
                    if ny_ad.strip():
                        guncel_yl = list(duz_yetkililer) + [{"ad": ny_ad.strip(), "unvan": ny_unv.strip(), "tel": ny_tel.strip(), "email": ny_mail.strip()}]
                        supabase.table("firmalar").update({"notlar": yetkililerle_not_birlestir(guncel_yl, d_not)}).eq("id", df_id).execute()
                        st.cache_data.clear()
                        st.rerun()

            if st.button("💾 Değişiklikleri Kaydet & Güncelle", type="primary", use_container_width=True, key=f"bag_d_kaydet_{df_id}"):
                u_lat_d, u_lon_d = duz_f_obj.get("enlem"), duz_f_obj.get("boylam")
                if d_adr.strip() != (duz_f_obj.get("adres") or "").strip():
                    bul_d = tekil_harita_sorgusu(f"{d_ad.strip()} {d_adr.strip()}") or tekil_harita_sorgusu(d_adr.strip())
                    if bul_d and bul_d[0].get("latitude"):
                        u_lat_d, u_lon_d = bul_d[0].get("latitude"), bul_d[0].get("longitude")
                supabase.table("firmalar").update({
                    "firma_adi": d_ad.strip(),
                    "durum": d_ust,
                    "il": d_il.strip(),
                    "ilce": d_ilce.strip(),
                    "bolge": d_ilce.strip(),
                    "alt_klasor": d_ak.strip() or "Genel",
                    "telefon": d_tel.strip() or "Yok",
                    "email": d_mail.strip() or "Yok",
                    "web_sitesi": d_web.strip(),
                    "adres": d_adr.strip(),
                    "enlem": u_lat_d,
                    "boylam": u_lon_d,
                    "notlar": yetkililerle_not_birlestir(duz_yetkililer, d_not)
                }).eq("id", df_id).execute()
                st.cache_data.clear()
                st.success(f"✅ '{d_ad.strip()}' bilgileri başarıyla güncellendi!")
                time.sleep(0.6)
                st.rerun()




# 14. PARÇA
else:
    @st.dialog("⚠️ Silme Onayı")
    def silme_onay_penceresi(silinecek_idler, aciklama):
        st.warning(f"**{aciklama}** kalıcı olarak silinecektir.")
        col_onay1, col_onay2 = st.columns(2)
        if col_onay1.button("✅ Evet, Sil", type="primary", use_container_width=True):
            for s_id in silinecek_idler:
                supabase.table("firmalar").delete().eq("id", s_id).execute()
            st.cache_data.clear()
            st.rerun()

        if col_onay2.button("❌ Vazgeç", use_container_width=True):
            st.rerun()

    aktif_durum = st.session_state["aktif_ekran"]
    sec_il = st.session_state["secili_il"]
    sec_ilce = st.session_state["secili_ilce"]
    sec_ak = st.session_state.get("secili_alt_klasor", "Tümü")

    baslik_ikon = "⭐ Çalıştığımız Firmalar" if aktif_durum == "CalistigimizFirmalar" else ("📁 Kayıtlı Firmalar" if aktif_durum == "Kaydedildi" else ("🤝 Görüşülen Firmalar" if aktif_durum == "Görüşüldü" else f"🗂️ {aktif_durum}"))
    konum_yolu = "Tüm Şehirler" if sec_il == "Tümü" else (f"{sec_il} > Tüm İlçeler" if sec_ilce == "Tümü" else (f"{sec_il} > {sec_ilce}" if sec_ak == "Tümü" else f"{sec_il} > {sec_ilce} > 🏷️ {sec_ak}"))
    havuz = [k for k in tum_kayitlar if k.get("durum") == aktif_durum]


    bolge_filtrelenmis = [
        k for k in havuz
        if (sec_il == "Tümü" or (k.get("il") or "Diğer") == sec_il)
        and (sec_ilce == "Tümü" or (k.get("ilce") or "Merkez") == sec_ilce)
        and (sec_ak == "Tümü" or (k.get("alt_klasor") or "Genel").strip() == sec_ak)
    ]

    ara_c1, ara_c2 = st.columns((2.6, 1.8))
    with ara_c1:
        klasor_ici_arama = st.text_input("🔍 Firma, Yetkili, Telefon, Adres veya Not Ara:", placeholder="Aranacak kelimeyi yazın...", key="kayitli_kelime_arama")
    with ara_c2:
        arama_kapsami = st.radio(
            "🎯 Arama Kapsamı:",
            ["📂 Bu Klasörde Ara", "🌐 Tüm Klasörlerde Ara"],
            horizontal=True,
            key="kayitli_arama_kapsami"
        )

    if klasor_ici_arama.strip():
        aranan_k = ascii_normalize(klasor_ici_arama)
        if arama_kapsami == "🌐 Tüm Klasörlerde Ara":
            taranacak_havuz = [
                k for k in tum_kayitlar
                if k.get("durum") not in ("SabitKonum", "AlarmAjanda", "SunumArsiv")
            ]
        else:
            taranacak_havuz = bolge_filtrelenmis

        filtrelenmis = [
            k for k in taranacak_havuz
            if aranan_k in ascii_normalize(f"{k.get('firma_adi', '')} {k.get('adres', '')} {k.get('telefon', '')} {k.get('email', '')} {k.get('notlar', '')}")
        ]
    else:
        filtrelenmis = bolge_filtrelenmis

    if klasor_ici_arama.strip() and arama_kapsami == "🌐 Tüm Klasörlerde Ara":
        st.title(f"🌐 Tüm Klasörlerde Arama Sonucu ({len(filtrelenmis)} Firma)")
    else:
        st.title(f"{baslik_ikon} | {konum_yolu} ({len(filtrelenmis)} Firma)")



    tab_liste, tab_firma_ekle, tab_ai_ele, tab_tasi, tab_sil, tab_rota, tab_mukerrer = st.tabs([
        f"📋 Firma Listesi ({len(filtrelenmis)})",
        "➕ Firma Ekle",
        "🤖 Toplu AI Süzgeci",
        "📂 Klasöre Taşı",
        "🗑️ Toplu Silme",
        "🗺️ Akıllı Rota Haritası",
        "🧹 Çift Kayıt Temizliği"
    ])

    if True:






        with tab_firma_ekle:
            st.info("İstediğiniz bir firmayı tüm iletişim, yetkili ve not bilgileriyle birlikte dilediğiniz **Üst Klasör** ve **Alt Klasör** altına manuel olarak kaydedebilirsiniz.")


            ust_kl_secenekler = {
                "CalistigimizFirmalar": "⭐ Çalıştığımız Firmalar",
                "Kaydedildi": "📁 Kayıtlı Firmalar",
                "Görüşüldü": "🤝 Görüşülen Firmalar"
            }
            for okl_m in ozel_ana_klasorler:
                if okl_m != "CalistigimizFirmalar":
                    ust_kl_secenekler[okl_m] = f"🗂️ {okl_m}"



            ust_kl_kodlari = list(ust_kl_secenekler.keys())
            varsayilan_ust_k_idx = ust_kl_kodlari.index(aktif_durum) if aktif_durum in ust_kl_kodlari else 0

            tum_iller_sira = sorted(list(TR_SEHIRLER.keys()))
            varsayilan_il_idx = tum_iller_sira.index(sec_il) if sec_il in tum_iller_sira else (tum_iller_sira.index("İstanbul") if "İstanbul" in tum_iller_sira else 0)

            fe_c1, fe_c2, fe_c3, fe_c4 = st.columns((1.5, 1.3, 1.3, 1.5))
            fe_ust_kl = fe_c1.selectbox(
                "📂 Hedef Üst Klasör*:",
                ust_kl_kodlari,
                index=varsayilan_ust_k_idx,
                format_func=lambda x: ust_kl_secenekler.get(x, x),
                key=f"fe_ust_kl_{aktif_durum}"
            )
            fe_il = fe_c2.selectbox("🏙️ Şehir (İl)*:", tum_iller_sira, index=varsayilan_il_idx, key=f"fe_il_{aktif_durum}")
            ilce_list_fe = TR_SEHIRLER.get(fe_il, ["Merkez"])
            varsayilan_ic_idx = ilce_list_fe.index(sec_ilce) if sec_ilce in ilce_list_fe else 0
            fe_ilce = fe_c3.selectbox("📍 İlçe*:", ilce_list_fe, index=varsayilan_ic_idx, key=f"fe_ilce_{aktif_durum}_{fe_il}")

            mevcut_ak_secenekleri = sorted(list(set(
                (k.get("alt_klasor") or "Genel").strip()
                for k in tum_kayitlar
                if k.get("durum") == fe_ust_kl and k.get("il") == fe_il and k.get("ilce") == fe_ilce
            )))
            if "Genel" not in mevcut_ak_secenekleri:
                mevcut_ak_secenekleri.insert(0, "Genel")
            if sec_ak != "Tümü" and sec_ak not in mevcut_ak_secenekleri:
                mevcut_ak_secenekleri.append(sec_ak)
            varsayilan_ak_idx = mevcut_ak_secenekleri.index(sec_ak) if sec_ak in mevcut_ak_secenekleri else 0

            fe_ak_sec = fe_c4.selectbox("🏷️ Mevcut Alt Klasör:", mevcut_ak_secenekleri, index=varsayilan_ak_idx, key=f"fe_ak_sec_{aktif_durum}_{fe_il}_{fe_ilce}")

            fe_b1, fe_b2 = st.columns((2.4, 1.6))
            fe_firma_adi = fe_b1.text_input("🏢 Firma Unvanı / Adı*:", placeholder="Örn: Özkan Makina Otomasyon Ltd. Şti.", key=f"fe_ad_{aktif_durum}")
            fe_yeni_ak = fe_b2.text_input("🆕 Veya Yeni Alt Klasör Adı Yazın:", placeholder="Boş bırakırsanız üstteki seçili alt klasöre gider", key=f"fe_yeni_ak_{aktif_durum}")

            fe_i1, fe_i2, fe_i3 = st.columns((1.3, 1.4, 1.5))
            fe_tel = fe_i1.text_input("📞 Firma Telefonu:", placeholder="Örn: 0216 393 00 00", key=f"fe_tel_{aktif_durum}")
            fe_email = fe_i2.text_input("✉️ Firma E-Postası:", placeholder="Örn: info@firma.com", key=f"fe_mail_{aktif_durum}")
            fe_web = fe_i3.text_input("🌐 Web Sitesi:", placeholder="Örn: https://firma.com", key=f"fe_web_{aktif_durum}")

            fe_adres = st.text_input("🗺️ Açık Adres (Rota haritası konumu otomatik bulunur):", placeholder="Örn: Aydınlı Mah. Birlik OSB 2. Sok. No:14 Tuzla / İstanbul", key=f"fe_adr_{aktif_durum}")


            if "tab_fe_yetkililer" not in st.session_state:
                st.session_state["tab_fe_yetkililer"] = []

            with st.expander(f"👤 Yetkili Kişiler ({len(st.session_state['tab_fe_yetkililer'])} Kişi) & İlk Not", expanded=True):
                if st.session_state["tab_fe_yetkililer"]:
                    for idx_ty, ty_obj in enumerate(st.session_state["tab_fe_yetkililer"]):
                        tc_a, tc_b = st.columns((5.0, 0.8))
                        tc_a.markdown(f"✅ **{ty_obj.get('ad', '')}** — {ty_obj.get('unvan') or '-'} | 📞 {ty_obj.get('tel') or '-'} | ✉️ {ty_obj.get('email') or '-'}")
                        if tc_b.button("🗑️ Sil", key=f"del_tab_y_{aktif_durum}_{idx_ty}", use_container_width=True):
                            st.session_state["tab_fe_yetkililer"].pop(idx_ty)
                            st.rerun()
                    st.divider()

                yk1, yk2, yk3, yk4, yk5 = st.columns((1.4, 1.2, 1.1, 1.3, 1.1))
                fe_y_ad = yk1.text_input("Yetkili Adı Soyadı:", placeholder="Örn: Mehmet Kaya", key=f"fe_yad_{aktif_durum}")
                fe_y_unvan = yk2.text_input("Ünvanı:", placeholder="Örn: Bakım Müdürü", key=f"fe_yunv_{aktif_durum}")
                fe_y_tel = yk3.text_input("Cep Tel:", placeholder="0532...", key=f"fe_ytel_{aktif_durum}")
                fe_y_mail = yk4.text_input("E-Posta:", placeholder="mehmet@...", key=f"fe_ymail_{aktif_durum}")
                with yk5:
                    st.write("")
                    if st.button("➕ Ekle", key=f"btn_tab_y_ekle_{aktif_durum}", use_container_width=True):
                        if fe_y_ad.strip():
                            st.session_state["tab_fe_yetkililer"].append({
                                "ad": fe_y_ad.strip(),
                                "unvan": fe_y_unvan.strip(),
                                "tel": fe_y_tel.strip(),
                                "email": fe_y_mail.strip()
                            })
                            for k_tclr in (f"fe_yad_{aktif_durum}", f"fe_yunv_{aktif_durum}", f"fe_ytel_{aktif_durum}", f"fe_ymail_{aktif_durum}"):
                                st.session_state.pop(k_tclr, None)
                            st.rerun()

                fe_ilk_not = st.text_area("📝 İlk Görüşme / Firma Notu:", height=80, key=f"fe_not_{aktif_durum}")

            if st.button("💾 Firmayı Seçili Klasöre Kaydet", type="primary", use_container_width=True, key=f"btn_fe_kaydet_{aktif_durum}"):
                if not fe_firma_adi.strip():
                    st.warning("⚠️ Lütfen Firma Unvanı / Adı alanını doldurun.")
                else:
                    hedef_ak_son = fe_yeni_ak.strip() if fe_yeni_ak.strip() else fe_ak_sec
                    lat_fe, lon_fe = None, None
                    bul_fe = tekil_harita_sorgusu(f"{fe_firma_adi.strip()} {fe_adres.strip()} {fe_ilce} {fe_il}".strip())
                    if bul_fe and bul_fe[0].get("latitude"):
                        lat_fe, lon_fe = bul_fe[0].get("latitude"), bul_fe[0].get("longitude")

                    yetkili_paket_fe = list(st.session_state.get("tab_fe_yetkililer", []))
                    if fe_y_ad.strip():
                        yetkili_paket_fe.append({
                            "ad": fe_y_ad.strip(),
                            "unvan": fe_y_unvan.strip(),
                            "tel": fe_y_tel.strip(),
                            "email": fe_y_mail.strip()
                        })

                    yeni_manuel_veri = {
                        "place_id": f"manuel_{ascii_normalize(fe_firma_adi)}_{ascii_normalize(fe_ilce)}_{int(time.time())}",
                        "firma_adi": fe_firma_adi.strip(),
                        "kategori_basligi": fe_il,
                        "bolge": fe_ilce,
                        "il": fe_il,
                        "ilce": fe_ilce,
                        "alt_klasor": hedef_ak_son,
                        "telefon": fe_tel.strip() or "Yok",
                        "email": fe_email.strip() or "Yok",
                        "adres": fe_adres.strip() or f"{fe_ilce}/{fe_il}",
                        "web_sitesi": fe_web.strip(),
                        "enlem": lat_fe,
                        "boylam": lon_fe,
                        "durum": fe_ust_kl,
                        "notlar": yetkililerle_not_birlestir(yetkili_paket_fe, fe_ilk_not.strip())
                    }
                    supabase.table("firmalar").upsert([yeni_manuel_veri], on_conflict="place_id").execute()
                    st.session_state["tab_fe_yetkililer"] = []
                    st.cache_data.clear()
                    st.success(f"✅ '{fe_firma_adi.strip()}' firması ({len(yetkili_paket_fe)} yetkili ile) kaydedildi!")
                    time.sleep(0.8)
                    st.rerun()






        st.markdown(
            """
            <style>
            [role="tablist"] {
                border-bottom: 3.5px solid #0284C7 !important;
                padding-bottom: 4px !important;
            }
            [data-baseweb="tab-border"],
            [data-baseweb="tab-highlight"] {
                display: none !important;
            }
            [role="tab"][aria-selected="true"] p {
                color: #38BDF8 !important;
                font-weight: 700 !important;
            }
            </style>
            """,
            unsafe_allow_html=True
        )



        with tab_mukerrer:
            with st.expander("🧹 Çift & Benzer Firma Karşılaştırma ve Temizleme Aracı", expanded=True):
                st.caption("Aynı/benzer isme veya aynı telefon numarasına sahip kayıtları gruplar; **tüm sonuçlar kapalı gelir**, dilediğiniz grubu açıp yan yana inceleyerek fazlalık olanı silebilirsiniz.")
                m_c1, m_c2, m_c3 = st.columns((2.8, 1.35, 0.85))
                with m_c1:
                    mukerrer_kapsam = st.radio(
                        "🎯 Tarama Kapsamı:",
                        ["📂 Bu Klasörde Ara", "🌐 Tüm Klasörlerde Ara"],
                        horizontal=True,
                        key="mukerrer_kapsam_radio"
                    )
                    eslesme_kriteri = st.radio(
                        "🔎 Eşleştirme Kriteri:",
                        ["🏢 Benzer Firma Adı", "🏢 + 📞 Kapsamlı (İsim + Telefon)"],
                        index=1,
                        horizontal=True,
                        key="mukerrer_kriter_radio"
                    )
                with m_c2:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    tara_tiklandi = st.button("🔍 Çift & Benzer Kayıtları Tara", type="primary", use_container_width=True, key="btn_tab_mukerrer_tara")
                with m_c3:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    ekran_temizle_tiklandi = st.button("🧹 Ekran Temizle", use_container_width=True, key="btn_tab_mukerrer_temizle")

            if ekran_temizle_tiklandi:
                st.session_state.pop("mukerrer_karsilastirma_gruplari", None)
                st.rerun()

            if tara_tiklandi:
                if mukerrer_kapsam == "🌐 Tüm Klasörlerde Ara":
                    taranacak_muk_havuz = [
                        k for k in tum_kayitlar
                        if k.get("durum") not in ("SabitKonum", "AlarmAjanda", "SunumArsiv", "TeklifArsiv")
                    ]
                else:
                    taranacak_muk_havuz = filtrelenmis

                gruplar = {}
                for kayit_item in taranacak_muk_havuz:
                    anahtarlar = []
                    ham_ad_m = str(kayit_item.get("firma_adi") or "")
                    ana_govde_ad = re.split(r"[:|\-–—\(\[]", ham_ad_m)[0]
                    temiz_ad_m = re.sub(r"\b(ltd|şti|sti|san|tic|a\.ş|as|ve|turizm|gıda|makina|makine|otomasyon|mühendislik)\b", " ", ascii_normalize(ana_govde_ad))
                    kelimeler_m = [w for w in temiz_ad_m.split() if len(w) >= 2]
                    cekirdek_kisa = " ".join(kelimeler_m[:2]).strip()
                    ilce_m = ascii_normalize(kayit_item.get("ilce", ""))
                    tel_rakam = re.sub(r"\D", "", str(kayit_item.get("telefon") or ""))[-10:]

                    if len(cekirdek_kisa) >= 4:
                        anahtarlar.append(f"AD:{cekirdek_kisa}_{ilce_m}")
                    if "Kapsamlı" in eslesme_kriteri:
                        if len(tel_rakam) == 10 and not tel_rakam.startswith("444"):
                            anahtarlar.append(f"TEL:{tel_rakam}")

                    for ak_m in anahtarlar:
                        gruplar.setdefault(ak_m, []).append(kayit_item)

                bulunan_gruplar = []
                gorulen_grup_imzasi = set()
                for g_key, g_liste in gruplar.items():
                    if len(g_liste) >= 2:
                        id_imza = tuple(sorted([x["id"] for x in g_liste]))
                        if id_imza not in gorulen_grup_imzasi:
                            gorulen_grup_imzasi.add(id_imza)
                            bulunan_gruplar.append((g_key, g_liste))

                st.session_state["mukerrer_karsilastirma_gruplari"] = bulunan_gruplar

            karsilastirma_gruplari = st.session_state.get("mukerrer_karsilastirma_gruplari")
            if karsilastirma_gruplari is not None:
                if not karsilastirma_gruplari:
                    st.success("✅ Seçilen kritere göre çift veya benzer kayıt bulunamadı!")
                else:
                    st.warning(f"⚠️ Toplam **{len(karsilastirma_gruplari)}** grupta çift / benzer kayıt tespit edildi. İncelemek istediğiniz gruba tıklayın:")
                    for g_idx, (g_baslik_kod, g_kayitlar) in enumerate(karsilastirma_gruplari, 1):
                        neden_etiket = "📞 Aynı Telefon" if g_baslik_kod.startswith("TEL:") else "🏢 Benzer Firma Adı"
                        with st.expander(f"🔎 Grup #{g_idx} — {g_kayitlar[0].get('firma_adi')} ({len(g_kayitlar)} Kayıt • {neden_etiket})", expanded=False):
                            sutunlar = st.columns(min(len(g_kayitlar), 3))
                            for k_i, k_obj in enumerate(g_kayitlar):
                                with sutunlar[k_i % len(sutunlar)]:
                                    y_list_m, temiz_not_m = nottan_yetkilileri_ayir(k_obj.get("notlar"))
                                    yetkili_ozet_m = ", ".join([f"{y.get('ad', '')} ({y.get('tel') or '-'})" for y in y_list_m]) if y_list_m else "Yok"
                                    ust_kl_ad = "📁 Kayıtlı Firmalar" if k_obj.get("durum") == "Kaydedildi" else ("🤝 Görüşülen Firmalar" if k_obj.get("durum") == "Görüşüldü" else f"🗂️ {k_obj.get('durum')}")
                                    tam_klasor_yolu = f"{ust_kl_ad} > {k_obj.get('il')}/{k_obj.get('ilce')} > 🏷️ {k_obj.get('alt_klasor') or 'Genel'}"
                                    with st.container(border=True):
                                        st.markdown(f"**#{k_i + 1} • {k_obj.get('firma_adi')}** <span style='font-size:12px; color:#94A3B8;'>({k_obj.get('il')}/{k_obj.get('ilce')} | 🏷️ {k_obj.get('alt_klasor') or 'Genel'})</span>", unsafe_allow_html=True)
                                        st.caption(f"Bulunduğu Klasör: **{tam_klasor_yolu}**")
                                        st.markdown(f"• **Tel:** `{k_obj.get('telefon') or 'Yok'}`")
                                        st.markdown(f"• **Web:** `{k_obj.get('web_sitesi') or 'Yok'}`")
                                        st.markdown(f"• **Adres:** {k_obj.get('adres') or '-'}")
                                        st.markdown(f"• **Yetkili:** {yetkili_ozet_m}")
                                        if temiz_not_m.strip():
                                            st.info(f"📝 **Özel Not:** {temiz_not_m.strip()}")
                                        else:
                                            st.caption("📝 Özel Not: Yok")

                                        if st.button(f"🗑️ #{k_i + 1}. Kaydı Sil", key=f"del_muk_{g_idx}_{k_obj['id']}", use_container_width=True):
                                            silinen_id = k_obj["id"]
                                            supabase.table("firmalar").delete().eq("id", silinen_id).execute()
                                            guncel_gruplar = []
                                            for grp_kod, grp_list in st.session_state.get("mukerrer_karsilastirma_gruplari", []):
                                                kalan_uyeler = [u for u in grp_list if u["id"] != silinen_id]
                                                if len(kalan_uyeler) >= 2:
                                                    guncel_gruplar.append((grp_kod, kalan_uyeler))
                                            st.session_state["mukerrer_karsilastirma_gruplari"] = guncel_gruplar
                                            st.cache_data.clear()
                                            st.toast(f"✅ #{k_i + 1}. kayıt silindi!")
                                            time.sleep(0.3)
                                            st.rerun()




# 15. PARÇA
        with tab_ai_ele:
            hedef_eleme_klasoru = st.selectbox("Uygun Olmayan Firmalar Hangi Ana Klasöre Taşınsın?", ozel_ana_klasorler, key="ai_ele_hedef_kl")
            if st.button("🤖 Klasördeki TÜM Firmaları AI ile Analiz Et ve İşaretle", type="primary"):
                toplam_f = len(filtrelenmis)
                tum_elenen_indeksler = set()
                ai_bar = st.progress(0.0, text="Analiz başlıyor...")
                kendi_tanitim = mevcut_hizmet_metni if mevcut_hizmet_metni else "Endüstriyel otomasyon, makine ve elektronik bakım onarım hizmetleri."
                for bas in range(0, toplam_f, 50):
                    bit = min(bas + 50, toplam_f)
                    toplu_metin = "\n".join([f"{idx}: {filtrelenmis[idx]['firma_adi']} | {filtrelenmis[idx].get('adres', '')}" for idx in range(bas, bit)])
                    eleme_prompt = f"BENİM FİRMAM:\n{kendi_tanitim}\n\nAşağıdaki işletmeleri SADECE isim ve adresine bakarak incele. Benim hizmetlerime ihtiyacı olma ihtimali BULUNMAYAN işletmelerin numaralarını virgülle yaz (Örn: 1, 4). Yoksa YOK yaz.\n\n{toplu_metin}"
                    ok_el, cevap_el = gemini_ile_yanit_uret(eleme_prompt)
                    if ok_el:
                        for s in re.findall(r"\d+", cevap_el):
                            num = int(s)
                            if bas <= num < bit:
                                tum_elenen_indeksler.add(num)
                    ai_bar.progress(bit / toplam_f, text=f"{bit}/{toplam_f} incelendi...")
                ai_bar.empty()
                for idx, f in enumerate(filtrelenmis):
                    st.session_state[f"ai_ele_chk_{f['id']}"] = (idx in tum_elenen_indeksler)
                st.success(f"**{len(tum_elenen_indeksler)}** uygun olmayan firma işaretlendi.")

            if st.toggle(f"🤖 AI Eleme Listesini Göster ({len(filtrelenmis)} Firma)", key="ai_ele_listesi_ac"):
                def ai_ele_hepsini_degistir():
                    for item in filtrelenmis:
                        st.session_state[f"ai_ele_chk_{item['id']}"] = st.session_state["ai_ele_tumunu_sec"]

                st.checkbox(f"☑️ Tümünü Seç / Kaldır ({len(filtrelenmis)})", key="ai_ele_tumunu_sec", on_change=ai_ele_hepsini_degistir)
                secilen_elenen_idler = [f["id"] for f in filtrelenmis if st.checkbox(f"{f['firma_adi']} — ({f.get('adres', '')})", key=f"ai_ele_chk_{f['id']}")]
                if secilen_elenen_idler and st.button(f"🗂️ İşaretli {len(secilen_elenen_idler)} Firmayı '{hedef_eleme_klasoru}' Klasörüne Taşı", type="primary"):
                    for e_id in secilen_elenen_idler:
                        supabase.table("firmalar").update({"durum": hedef_eleme_klasoru}).eq("id", e_id).execute()
                    st.rerun()
            else:
                st.info("Klasörün hızlı açılması için eleme listesi gizlendi. Listeyi görmek için yukarıdaki anahtarı açın.")
 
# 16. PARÇA
        with tab_tasi:
            st.info("Seçtiğiniz firmaları isterseniz sol menüdeki bir **Üst Klasöre (Ana Klasör)** isterseniz bir **Alt Klasöre** taşıyabilir, aynı ekrandan yeni klasör oluşturabilirsiniz:")
            
            tasi_tur = st.radio(
                "🎯 Taşıma Hedefi Seçin:",
                ["📂 Üst Klasöre Taşı (Ana Klasör)", "🏷️ Alt Klasöre Taşı (Semt / Etiket)"],
                horizontal=True,
                key="tasi_hedef_turu_radio"
            )

            if "gecici_alt_klasorler_tasi" not in st.session_state:
                st.session_state["gecici_alt_klasorler_tasi"] = []

            t_col1, t_col2, t_col3 = st.columns((2.2, 2, 1.3))

            if tasi_tur == "📂 Üst Klasöre Taşı (Ana Klasör)":

                ust_klasor_etiketleri = {
                    "CalistigimizFirmalar": "⭐ Çalıştığımız Firmalar",
                    "Kaydedildi": "📁 Kayıtlı Firmalar",
                    "Görüşüldü": "🤝 Görüşülen Firmalar"
                }
                for okl in ozel_ana_klasorler:
                    if okl != "CalistigimizFirmalar":
                        ust_klasor_etiketleri[okl] = f"🗂️ {okl}"




                ust_kod_listesi = list(ust_klasor_etiketleri.keys())
                varsayilan_ust_idx = 0
                if st.session_state.get("son_olusan_ust_kl") in ust_kod_listesi:
                    varsayilan_ust_idx = ust_kod_listesi.index(st.session_state["son_olusan_ust_kl"])

                with t_col1:
                    secilen_hedef_kod = st.selectbox(
                        "Hedef Üst Klasör:",
                        ust_kod_listesi,
                        index=varsayilan_ust_idx,
                        format_func=lambda x: ust_klasor_etiketleri.get(x, x),
                        key="tasi_ust_sec_box"
                    )
                with t_col2:
                    yeni_ust_girisi = st.text_input("Yeni Üst Klasör Adı:", placeholder="Örn: Teklif Verilenler, VIP, Önemsiz", key="tasi_yeni_ust_inp")
                with t_col3:
                    st.write("")
                    if st.button("➕ Üst Klasör Oluştur", use_container_width=True, key="btn_tasi_ust_ekle"):
                        y_ust = yeni_ust_girisi.strip()
                        if y_ust and y_ust not in ("Kaydedildi", "Görüşüldü", "SabitKonum"):
                            if y_ust not in ozel_ana_klasorler:
                                ozel_ana_klasorler.append(y_ust)
                                ana_klasorleri_kaydet(ozel_ana_klasorler)
                            st.session_state["son_olusan_ust_kl"] = y_ust
                            st.success(f"'{y_ust}' üst klasörü oluşturuldu!")
                            time.sleep(0.5)
                            st.rerun()
            else:
                alt_kl_listesi = sorted(list(set(
                    (k.get("alt_klasor") or "Genel").strip()
                    for k in tum_kayitlar
                    if (sec_il == "Tümü" or k.get("il") == sec_il)
                    and (sec_ilce == "Tümü" or k.get("ilce") == sec_ilce)
                )))
                if "Genel" not in alt_kl_listesi:
                    alt_kl_listesi.insert(0, "Genel")
                for gak in st.session_state["gecici_alt_klasorler_tasi"]:
                    if gak not in alt_kl_listesi:
                        alt_kl_listesi.append(gak)

                varsayilan_alt_idx = 0
                if st.session_state.get("son_olusan_alt_kl_tasi") in alt_kl_listesi:
                    varsayilan_alt_idx = alt_kl_listesi.index(st.session_state["son_olusan_alt_kl_tasi"])

                with t_col1:
                    secilen_hedef_kod = st.selectbox(
                        "Hedef Alt Klasör:",
                        alt_kl_listesi,
                        index=varsayilan_alt_idx,
                        key="tasi_alt_sec_box"
                    )
                with t_col2:
                    yeni_alt_girisi = st.text_input("Yeni Alt Klasör Adı:", placeholder="Örn: İmes Sanayi, Tuzla OSB", key="tasi_yeni_alt_inp")
                with t_col3:
                    st.write("")
                    if st.button("➕ Alt Klasör Oluştur", use_container_width=True, key="btn_tasi_alt_ekle"):
                        y_alt = yeni_alt_girisi.strip()
                        if y_alt:
                            if y_alt not in st.session_state["gecici_alt_klasorler_tasi"]:
                                st.session_state["gecici_alt_klasorler_tasi"].append(y_alt)
                            st.session_state["son_olusan_alt_kl_tasi"] = y_alt
                            st.success(f"'{y_alt}' alt klasörü oluşturuldu!")
                            time.sleep(0.5)
                            st.rerun()
# buradan
            if st.toggle(f"📂 Taşınacak Firma Listesini Yükle ({len(filtrelenmis)} Firma)", key="tasi_listesi_ac"):
                def tasi_hepsini_degistir():
                    for item in filtrelenmis:
                        st.session_state[f"tasi_chk_{item['id']}"] = st.session_state["tasi_tumunu_sec"]

                st.checkbox(f"☑️ Tümünü Seç ({len(filtrelenmis)} Firma)", key="tasi_tumunu_sec", on_change=tasi_hepsini_degistir)
                tasinacak_idler = []
                for f in filtrelenmis:
                    mevcut_durum_ad = "Kayıtlı Firmalar" if f.get("durum") == "Kaydedildi" else ("Görüşülen Firmalar" if f.get("durum") == "Görüşüldü" else f.get("durum"))
                    if st.checkbox(f"{f['firma_adi']} [{mevcut_durum_ad} > {f.get('alt_klasor') or 'Genel'}]", key=f"tasi_chk_{f['id']}"):
                        tasinacak_idler.append(f["id"])

                if tasinacak_idler:
                    hedef_gosterim = ust_klasor_etiketleri.get(secilen_hedef_kod, secilen_hedef_kod) if tasi_tur == "📂 Üst Klasöre Taşı (Ana Klasör)" else secilen_hedef_kod
                    if st.button(f"📂 Seçili {len(tasinacak_idler)} Firmayı '{hedef_gosterim}' Klasörüne Taşı", type="primary"):
                        guncelleme = {"durum": secilen_hedef_kod} if tasi_tur == "📂 Üst Klasöre Taşı (Ana Klasör)" else {"alt_klasor": secilen_hedef_kod}
                        for t_id in tasinacak_idler:
                            supabase.table("firmalar").update(guncelleme).eq("id", t_id).execute()
                        st.success(f"{len(tasinacak_idler)} firma '{hedef_gosterim}' klasörüne taşındı!")
                        time.sleep(0.7)
                        st.rerun()
            else:
                st.info("Klasörün hızlı açılması için taşıma listesi gizlendi. Seçim yapmak için yukarıdaki anahtarı açın.")

        
        with tab_sil:
            if st.toggle(f"🗑️ Toplu Silme Listesini Yükle ({len(filtrelenmis)} Firma)", key="sil_listesi_ac"):
                def sil_hepsini_degistir():
                    for item in filtrelenmis:
                        st.session_state[f"sil_chk_{item['id']}"] = st.session_state["sil_tumunu_sec"]

                st.checkbox(f"☑️ Tümünü Seç ({len(filtrelenmis)})", key="sil_tumunu_sec", on_change=sil_hepsini_degistir)
                secilen_idler = [f["id"] for f in filtrelenmis if st.checkbox(f"{f['firma_adi']} - {f.get('adres', '')}", key=f"sil_chk_{f['id']}")]
                if secilen_idler and st.button(f"🚨 Seçili {len(secilen_idler)} Firmayı Sil", type="primary"):
                    silme_onay_penceresi(secilen_idler, f"{len(secilen_idler)} adet firma")
            else:
                st.info("Klasörün hızlı açılması için liste gizlendi. Toplu silme yapmak için yukarıdaki anahtarı açın.")


# 17. PARÇA
        with tab_rota:
            ev_kayit = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_konum_ev"), None)
            is_kayit = next((k for k in tum_kayitlar if k.get("place_id") == "sabit_konum_is"), None)

            with st.expander("⚙️ Sabit Ev ve İş Yeri Adreslerimi Ayarla", expanded=(not ev_kayit and not is_kayit)):
                ay_col1, ay_col2 = st.columns(2)
                yeni_ev_adr = ay_col1.text_input("🏠 Ev Adresim:", value=ev_kayit.get("adres", "") if ev_kayit else "")
                yeni_is_adr = ay_col2.text_input("🏢 İş Yeri Adresim:", value=is_kayit.get("adres", "") if is_kayit else "")
                if st.button("💾 Ev ve İş Yeri Adreslerini Kaydet", key="btn_sabit_konum_kaydet"):
                    for kod_id, ad_etiket, girilen_adr in [("sabit_konum_ev", "Evim", yeni_ev_adr), ("sabit_konum_is", "İş Yerim", yeni_is_adr)]:
                        if girilen_adr.strip():
                            lat_k, lon_k = None, None
                            bul_k = tekil_harita_sorgusu(girilen_adr.strip())
                            if bul_k and bul_k[0].get("latitude"):
                                lat_k, lon_k = bul_k[0].get("latitude"), bul_k[0].get("longitude")
                            supabase.table("firmalar").upsert([{"place_id": kod_id, "firma_adi": f"SABİT - {ad_etiket}", "kategori_basligi": "Sabit", "bolge": "Sabit", "il": "Sabit", "ilce": "Sabit", "alt_klasor": "Sabit", "telefon": "Yok", "email": "Yok", "adres": girilen_adr.strip(), "web_sitesi": "", "enlem": lat_k, "boylam": lon_k, "durum": "SabitKonum", "notlar": ""}], on_conflict="place_id").execute()
                    st.rerun()

            if "rota_havuzu_idleri" not in st.session_state:
                st.session_state["rota_havuzu_idleri"] = set()
            if "rota_baslangic_secim" not in st.session_state:
                st.session_state["rota_baslangic_secim"] = "Otomatik (Seçili İlk Firma)"
            if "rota_donus_secim" not in st.session_state:
                st.session_state["rota_donus_secim"] = "Dönüş Yok (Son Firmada Bitir)"

            havuz_firmalari = [k for k in tum_kayitlar if k["id"] in st.session_state["rota_havuzu_idleri"]]
            ust_r_col1, ust_r_col2 = st.columns((3, 1))
            if not havuz_firmalari:
                ust_r_col1.warning("👈 Önce **'📋 Firma Listesi'** sekmesinden firmaların yanındaki **'🗺️ Rotaya Seç'** kutularını işaretleyin.")
            else:
                ust_r_col1.info(f"Listeden seçtiğiniz **{len(havuz_firmalari)}** firma aşağıda listelendi:")

            if ust_r_col2.button("🗑️ Rotayı Sıfırla", use_container_width=True):
                st.session_state["rota_havuzu_idleri"] = set()
                for k_key in list(st.session_state.keys()):
                    if k_key.startswith("ana_rota_chk_") or k_key.startswith("alt_rota_chk_"):
                        st.session_state[k_key] = False
                st.rerun()

            secilen_rota_firmalari = []
            if havuz_firmalari:
                from urllib.parse import quote
                for hf in havuz_firmalari:
                    h_lat, h_lon = hf.get("enlem"), hf.get("boylam")
                    hedef_il_ilce = f"{hf.get('ilce', '')} {hf.get('il', '')}".strip()
                    yanlis_konum_mu = False
                    fark_bilgi = ""
                    gercek_harita_yeri = ""

                    if h_lat is not None and h_lon is not None:
                        gercek_harita_yeri = koordinattan_gercek_adres_bul(float(h_lat), float(h_lon))
                        if hedef_il_ilce:
                            ilce_gps = bolge_koordinat_getir(hedef_il_ilce)
                            if ilce_gps:
                                p_gps = ilce_gps.replace("@", "").split(",")
                                fark_km = mesafe_hesapla_km(float(h_lat), float(h_lon), float(p_gps[0]), float(p_gps[1]))
                                if fark_km > 25.0:
                                    yanlis_konum_mu = True
                                    fark_bilgi = f" (Kayıtlı ilçeye {fark_km:.0f} km uzakta!)"

                        harita_hedef_url = "https://www.google." + f"com/maps/search/?api=1&query={h_lat},{h_lon}"
                        harita_yer_metni = gercek_harita_yeri if gercek_harita_yeri else f"{h_lat}, {h_lon}"
                        ipucu_metni = f"📍 Haritada Gideceği Gerçek Yer: {harita_yer_metni}{fark_bilgi} | Kayıtlı: {hf.get('adres', '')}"
                    else:
                        temiz_q = re.sub(r"\[.*?\]", "", hf["firma_adi"]).strip() + " " + hf.get("adres", "")
                        harita_hedef_url = "https://www.google." + f"com/maps/search/?api=1&query={quote(temiz_q.strip())}"
                        ipucu_metni = f"Koordinat yok, haritada aranacak: {temiz_q.strip()}"
                        yanlis_konum_mu = True

                    konum_ikonu = "📍⚠️" if yanlis_konum_mu else "📍"
                    rc_chk, rc_ikon = st.columns((0.35, 6.0))

                    if rc_chk.checkbox("", value=True, key=f"alt_rota_chk_{hf['id']}", label_visibility="collapsed"):
                        secilen_rota_firmalari.append(hf)

                    if yanlis_konum_mu and gercek_harita_yeri:
                        kopya_metin = gercek_harita_yeri.replace("'", "\\'").replace('"', "&quot;")
                        kopya_html = (
                            f"""<span onclick="navigator.clipboard.writeText('{kopya_metin}'); this.innerHTML='✅ Kopyalandı!'; setTimeout(()=>{{this.innerHTML='📋 {kopya_metin}';}}, 1800);" """
                            f"""title="Gerçek adresi panoya kopyalamak için tıklayın" """
                            f"""style="background-color: rgba(250, 204, 21, 0.18); color: #FDE047; border: 1px solid #CA8A04; padding: 2px 8px; border-radius: 5px; font-size: 13px; margin-left: 8px; cursor: pointer; display: inline-block;">"""
                            f"""📋 {gercek_harita_yeri}</span>"""
                        )
                    else:
                        kopya_html = ""

                    rc_ikon.markdown(
                        f"""
                        <div style="padding-top: 4px; font-size: 15px;">
                            ✅ <b>{hf['firma_adi']}</b> <span style="color: #9ca3af;">({hf.get('ilce', '')})</span>
                            <a href="{harita_hedef_url}" target="_blank" title="{ipucu_metni}" style="text-decoration: none; font-size: 17px; margin-left: 6px; cursor: pointer;">{konum_ikonu}</a>
                            {kopya_html}
                        </div>
                        """,
                        unsafe_allow_html=True
                    )



# 18. PARÇA

            if len(secilen_rota_firmalari) >= 1:
                from urllib.parse import quote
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
                secilen_baslangic = r_sec_col1.selectbox("🚩 Başlangıç Noktası:", baslangic_secenekleri, key="rota_baslangic_secim")
                secilen_donus = r_sec_col2.selectbox("🏁 Dönüş Noktası:", donus_secenekleri, key="rota_donus_secim")

                # Koordinatları çek (Mesafe sınırı olmadan, ilçe bilgisiyle en doğru eşleşmeyi al)
                koordinatli_duraklar = []
                supheli_adresler = []
                for rf in secilen_rota_firmalari:
                    lat, lon = rf.get("enlem"), rf.get("boylam")
                    hedef_il_ilce = f"{rf.get('ilce', '')} {rf.get('il', '')}".strip()

                    if lat is None or lon is None:
                        temiz_f_ad = re.sub(r"\[.*?\]", "", rf["firma_adi"]).strip()
                        sorgu_metni = f"{temiz_f_ad} {rf.get('adres', '')} {hedef_il_ilce}".strip()
                        bul = tekil_harita_sorgusu(sorgu_metni)
                        if bul and bul[0].get("latitude"):
                            lat, lon = bul[0].get("latitude"), bul[0].get("longitude")
                            supabase.table("firmalar").update({"enlem": lat, "boylam": lon}).eq("id", rf["id"]).execute()

                    if lat is not None and lon is not None:
                        rf_k = dict(rf)
                        rf_k["enlem"], rf_k["boylam"] = float(lat), float(lon)
                        koordinatli_duraklar.append(rf_k)

                        # Kayıtlı ilçe ile harita koordinatı arasında büyük fark varsa sadece UYARI listesine ekle (engellemez)
                        if hedef_il_ilce:
                            ilce_gps = bolge_koordinat_getir(hedef_il_ilce)
                            if ilce_gps:
                                p_gps = ilce_gps.replace("@", "").split(",")
                                fark_km = mesafe_hesapla_km(float(lat), float(lon), float(p_gps[0]), float(p_gps[1]))
                                if fark_km > 25.0:
                                    supheli_adresler.append(f"**{rf['firma_adi']}** (Kayıtlı: `{hedef_il_ilce}`, Harita konumu merkeze `{fark_km:.0f} km` uzaklıkta)")
                    else:
                        supheli_adresler.append(f"**{rf['firma_adi']}** (Harita koordinatı bulunamadı, adres kontrolü gerekli)")

                # Rota Öncesi Adres Kontrol ve Onay Paneli
                mevcut_secim_imzasi = "_".join(sorted([str(x["id"]) for x in secilen_rota_firmalari])) + f"_{secilen_baslangic}_{secilen_donus}"
                if st.session_state.get("onaylanan_rota_imzasi") != mevcut_secim_imzasi:
                    st.warning("🔍 **Rota Oluşturmadan Önce Son Adres & Konum Kontrolü:**")
                    if supheli_adresler:
                        st.error("⚠️ **Dikkat — Adres / Konum Uyuşmazlığı Tespit Edildi:**\n" + "\n".join([f"- {s}" for s in supheli_adresler]))

                    with st.expander("✏️ Durak Adreslerini Kontrol Et / Düzelt", expanded=bool(supheli_adresler)):
                        for rf_duz in secilen_rota_firmalari:
                            st.markdown(f"**{rf_duz['firma_adi']}** *(Kayıtlı: {rf_duz.get('il', '')} / {rf_duz.get('ilce', '')})*")
                            d_c1, d_c2, d_c3 = st.columns((3, 1.5, 1.4))
                            yeni_r_adr = d_c1.text_input("Adres:", value=rf_duz.get("adres", ""), key=f"onay_adr_{rf_duz['id']}", label_visibility="collapsed")
                            yeni_r_ilce = d_c2.text_input("İlçe:", value=rf_duz.get("ilce", ""), key=f"onay_ic_{rf_duz['id']}", label_visibility="collapsed")
                            if d_c3.button("💾 Adresi Güncelle", key=f"btn_onay_duz_{rf_duz['id']}", use_container_width=True):
                                n_lat, n_lon = None, None
                                temiz_ad_g = re.sub(r"\[.*?\]", "", rf_duz["firma_adi"]).strip()
                                bul_yeni = tekil_harita_sorgusu(f"{temiz_ad_g} {yeni_r_adr.strip()} {yeni_r_ilce.strip()}") or tekil_harita_sorgusu(f"{yeni_r_adr.strip()} {yeni_r_ilce.strip()}")
                                if bul_yeni and bul_yeni[0].get("latitude"):
                                    n_lat, n_lon = bul_yeni[0].get("latitude"), bul_yeni[0].get("longitude")
                                supabase.table("firmalar").update({
                                    "adres": yeni_r_adr.strip(),
                                    "ilce": yeni_r_ilce.strip(),
                                    "bolge": yeni_r_ilce.strip(),
                                    "enlem": n_lat,
                                    "boylam": n_lon
                                }).eq("id", rf_duz["id"]).execute()
                                st.success("✅ Adres ve harita konumu güncellendi!")
                                time.sleep(0.5)
                                st.rerun()

                    if st.button("✅ Adresleri Kontrol Ettim, Rotayı Oluştur", type="primary", use_container_width=True):
                        st.session_state["onaylanan_rota_imzasi"] = mevcut_secim_imzasi
                        st.rerun()
                else:
                    baslangic_noktasi = {"id": "ev_bas", "firma_adi": "🏠 Evim (Başlangıç)", "adres": ev_kayit["adres"], "enlem": float(ev_kayit["enlem"]), "boylam": float(ev_kayit["boylam"])} if (secilen_baslangic == "🏠 Evim" and ev_kayit) else ({"id": "is_bas", "firma_adi": "🏢 İş Yerim (Başlangıç)", "adres": is_kayit["adres"], "enlem": float(is_kayit["enlem"]), "boylam": float(is_kayit["boylam"])} if (secilen_baslangic == "🏢 İş Yerim" and is_kayit) else None)
                    donus_noktasi = {"id": "ev_bit", "firma_adi": "🏠 Evim (Dönüş)", "adres": ev_kayit["adres"], "enlem": float(ev_kayit["enlem"]), "boylam": float(ev_kayit["boylam"])} if (secilen_donus == "🏠 Evime Dön" and ev_kayit) else ({"id": "is_bit", "firma_adi": "🏢 İş Yerim (Dönüş)", "adres": is_kayit["adres"], "enlem": float(is_kayit["enlem"]), "boylam": float(is_kayit["boylam"])} if (secilen_donus == "🏢 İş Yerime Dön" and is_kayit) else None)

                    if (len(koordinatli_duraklar) + (1 if baslangic_noktasi else 0) + (1 if donus_noktasi else 0)) >= 2 and len(koordinatli_duraklar) >= 1:
                        if baslangic_noktasi:
                            sirali_rota = [baslangic_noktasi]
                            kalanlar = list(koordinatli_duraklar)
                        else:
                            ilk_durak = next((d for d in koordinatli_duraklar if d["firma_adi"] == secilen_baslangic), koordinatli_duraklar[0]) if secilen_baslangic != "Otomatik (Seçili İlk Firma)" else koordinatli_duraklar[0]
                            sirali_rota = [ilk_durak]
                            kalanlar = [d for d in koordinatli_duraklar if d["id"] != ilk_durak["id"]]

                        while kalanlar:
                            son = sirali_rota[-1]
                            en_yakin = min(kalanlar, key=lambda x: mesafe_hesapla_km(son["enlem"], son["boylam"], x["enlem"], x["boylam"]))
                            sirali_rota.append(en_yakin)
                            kalanlar.remove(en_yakin)
                        if donus_noktasi:
                            sirali_rota.append(donus_noktasi)

                        def durak_harita_metni(d_obj):
                            temiz_isim = re.sub(r"\[.*?\]|🏠|🏢|\(Başlangıç\)|\(Dönüş\)", "", d_obj["firma_adi"]).strip()
                            if d_obj.get("id") in ("ev_bas", "ev_bit", "is_bas", "is_bit"):
                                return d_obj.get("adres") or f"{d_obj['enlem']},{d_obj['boylam']}"
                            return f"{temiz_isim}, {d_obj.get('adres', '')}".strip(", ")

                        yol_koordinatlari, toplam_yol_km, toplam_sure_dk, adim_detaylari = [], 0.0, 0, []
                        try:
                            koordinat_str = ";".join([f"{d['boylam']},{d['enlem']}" for d in sirali_rota])
                            osrm_url = "http://router." + f"project-osrm.org/route/v1/driving/{koordinat_str}?overview=full&geometries=geojson"
                            osrm_resp = requests.get(osrm_url, timeout=8)
                            if osrm_resp.status_code == 200 and osrm_resp.json().get("routes"):
                                route_data = osrm_resp.json()["routes"][0]
                                yol_koordinatlari = route_data["geometry"]["coordinates"]
                                toplam_yol_km = route_data["distance"] / 1000.0
                                toplam_sure_dk = int(round(route_data["duration"] / 60.0))
                                for idx_l, leg in enumerate(route_data.get("legs", [])):
                                    d1, d2 = sirali_rota[idx_l], sirali_rota[idx_l + 1]
                                    adim_url = "https://www.google." + f"com/maps/dir/?api=1&origin={quote(durak_harita_metni(d1))}&destination={quote(durak_harita_metni(d2))}"
                                    adim_detaylari.append(
                                        f"**{idx_l+1}.** {d1['firma_adi']} ➡️ **{idx_l+2}.** [{d2['firma_adi']}]({adim_url}) "
                                        f"(`{leg['distance']/1000.0:.1f} km` • `~{max(1, int(round(leg['duration']/60.0)))} dk`) — [🗺️ Haritada Gör]({adim_url})"
                                    )
                        except Exception:
                            pass

                        if not yol_koordinatlari:
                            yol_koordinatlari = [[d["boylam"], d["enlem"]] for d in sirali_rota]
                            for idx_l in range(len(sirali_rota) - 1):
                                d1, d2 = sirali_rota[idx_l], sirali_rota[idx_l + 1]
                                k_km = mesafe_hesapla_km(d1["enlem"], d1["boylam"], d2["enlem"], d2["boylam"])
                                toplam_yol_km += k_km
                                adim_url = "https://www.google." + f"com/maps/dir/?api=1&origin={quote(durak_harita_metni(d1))}&destination={quote(durak_harita_metni(d2))}"
                                adim_detaylari.append(
                                    f"**{idx_l+1}.** {d1['firma_adi']} ➡️ **{idx_l+2}.** [{d2['firma_adi']}]({adim_url}) "
                                    f"(`{k_km:.1f} km`) — [🗺️ Haritada Gör]({adim_url})"
                                )

                        st.success(f"🧭 **Rota Hazır ({len(sirali_rota)} Durak)** | 🚗 Toplam Yol: **{toplam_yol_km:.1f} km** | ⏱️ **~{toplam_sure_dk} dk**")
                        with st.expander("📋 Duraklar Arası Mesafe Detayları (Tıklayıp Haritada Açabilirsiniz)", expanded=True):
                            for adim in adim_detaylari:
                                st.markdown(adim)

                        r_buton_c1, r_buton_c2 = st.columns((3, 1.2))
                        tum_durak_linkleri = "/".join([quote(durak_harita_metni(d)) for d in sirali_rota])
                        gmaps_url = "https://www.google." + f"com/maps/dir/{tum_durak_linkleri}"
                        r_buton_c1.link_button("📱 Tüm Rotayı Google Haritalar Navigasyonda Aç", gmaps_url, type="primary", use_container_width=True)
                        if r_buton_c2.button("✏️ Adresleri Tekrar Düzenle", use_container_width=True):
                            st.session_state["onaylanan_rota_imzasi"] = ""
                            st.rerun()

                        import pydeck as pdk
                        nokta_verisi = []
                        for i, d in enumerate(sirali_rota):
                            renk = list((46, 204, 113, 240)) if i == 0 else (list((30, 144, 255, 240)) if i == len(sirali_rota) - 1 else list((255, 75, 75, 240)))
                            nokta_verisi.append({"lat": d["enlem"], "lon": d["boylam"], "numara": str(i + 1), "ad": f"{i+1}. {d['firma_adi']}", "adres": d.get("adres", ""), "renk": renk})

                        st.pydeck_chart(pdk.Deck(
                            map_style="https://basemaps." + "https://cartocdn.com",
                            initial_view_state=pdk.ViewState(latitude=sum(d["enlem"] for d in sirali_rota)/len(sirali_rota), longitude=sum(d["boylam"] for d in sirali_rota)/len(sirali_rota), zoom=12, pitch=0),
                            layers=[
                                pdk.Layer("PathLayer", data=[{"path": yol_koordinatlari}], get_path="path", get_color=list((0, 102, 255, 220)), width_scale=10, width_min_pixels=4),
                                pdk.Layer("ScatterplotLayer", data=nokta_verisi, get_position="[lon, lat]", get_fill_color="renk", get_radius=120, radius_min_pixels=12, pickable=True),
                                pdk.Layer("TextLayer", data=nokta_verisi, get_position="[lon, lat]", get_text="numara", get_size=14, get_color=list((255, 255, 255, 255)), get_alignment_baseline="'center'")
                            ],
                            tooltip={"text": "{ad}\n{adres}"}
                        ))

# 19. PARÇA
        with tab_liste:
            if not filtrelenmis:
                st.info("Bu klasörde henüz firma bulunmuyor. Üstteki **➕ Firma Ekle** sekmesinden veya **🔍 Akıllı Firma Arama** ekranından bu klasöre firma ekleyebilirsiniz.")
            st.markdown(
                """

                <style>
                .hizli-yon-kutu { position: fixed; right: 18px; bottom: 85px; z-index: 99999; display: flex; flex-direction: column; gap: 8px; }
                .hizli-yon-btn { background-color: #1E90FF; color: white !important; text-decoration: none !important; width: 40px; height: 40px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 18px; font-weight: bold; box-shadow: 0 3px 8px rgba(0,0,0,0.3); }
                </style>
                <div id="sayfa-en-ust"></div>
                <div class="hizli-yon-kutu">
                    <a class="hizli-yon-btn" href="#sayfa-en-ust" title="En Üste Çık">⬆️</a>
                    <a class="hizli-yon-btn" href="#sayfa-en-alt" title="En Alta İn">⬇️</a>
                </div>
                """,
                unsafe_allow_html=True
            )
            if "rota_havuzu_idleri" not in st.session_state:
                st.session_state["rota_havuzu_idleri"] = set()

            sayfa_boyutu = 25
            toplam_kayit_sayisi = len(filtrelenmis)
            toplam_sayfa = max(1, math.ceil(toplam_kayit_sayisi / sayfa_boyutu))
            sayfa_anahtari = f"sayfa_no_{aktif_durum}_{sec_il}_{sec_ilce}_{sec_ak}"
            if sayfa_anahtari not in st.session_state:
                st.session_state[sayfa_anahtari] = 1
            if st.session_state[sayfa_anahtari] > toplam_sayfa:
                st.session_state[sayfa_anahtari] = toplam_sayfa

            if toplam_sayfa > 1:
                kutu_key = f"sel_box_{sayfa_anahtari}"
                if kutu_key not in st.session_state or st.session_state[kutu_key] > toplam_sayfa:
                    st.session_state[kutu_key] = st.session_state[sayfa_anahtari]

                def _sayfa_git(fark_degeri, s_key, k_key):
                    hedef_no = st.session_state[s_key] + fark_degeri
                    st.session_state[s_key] = hedef_no
                    st.session_state[k_key] = hedef_no

                def _kutu_degisti(s_key, k_key):
                    st.session_state[s_key] = st.session_state[k_key]

                st.caption(f"📄 **Sayfa Seçin** (Toplam **{toplam_sayfa}** Sayfa • **{toplam_kayit_sayisi}** Firma):")
                sp_c1, sp_c2, sp_c3 = st.columns((1.1, 2.2, 1.1), vertical_alignment="center")
                with sp_c1:
                    st.button(
                        "⬅️ Önceki Sayfa",
                        disabled=(st.session_state[sayfa_anahtari] <= 1),
                        key=f"prev_{sayfa_anahtari}",
                        on_click=_sayfa_git,
                        args=(-1, sayfa_anahtari, kutu_key),
                        use_container_width=True
                    )
                with sp_c2:
                    st.selectbox(
                        "Sayfa Seçin",
                        options=list(range(1, toplam_sayfa + 1)),
                        format_func=lambda s: f"{s}. Sayfa ({(s-1)*sayfa_boyutu + 1} - {min(s*sayfa_boyutu, toplam_kayit_sayisi)}. Kayıtlar)",
                        key=kutu_key,
                        on_change=_kutu_degisti,
                        args=(sayfa_anahtari, kutu_key),
                        label_visibility="collapsed"
                    )
                with sp_c3:
                    st.button(
                        "Sonraki Sayfa ➡️",
                        disabled=(st.session_state[sayfa_anahtari] >= toplam_sayfa),
                        key=f"next_{sayfa_anahtari}",
                        on_click=_sayfa_git,
                        args=(1, sayfa_anahtari, kutu_key),
                        use_container_width=True
                    )




            baslangic_idx = (st.session_state[sayfa_anahtari] - 1) * sayfa_boyutu
            gosterilecek_sayfa_firmalari = filtrelenmis[baslangic_idx : baslangic_idx + sayfa_boyutu]

            for firma in gosterilecek_sayfa_firmalari:



                ak_rozet = f" | 🏷️ {firma.get('alt_klasor') or 'Genel'}"
                web_bilgi = f" &nbsp;|&nbsp; 🌐 <a href='{firma['web_sitesi']}' target='_blank'>Web Sitesi</a>" if firma.get("web_sitesi") else ""
                gorusuldu_mu = (firma.get("durum") == "Görüşüldü")
                kart_kenar_rengi = "#2ECC71" if gorusuldu_mu else "#E74C3C"



                yetkili_listesi_kart, temiz_not_metni = nottan_yetkilileri_ayir(firma.get("notlar"))
                if yetkili_listesi_kart:
                    yetkili_parcalar = []
                    for y_kisi in yetkili_listesi_kart:
                        y_ad = y_kisi.get("ad", "").strip()
                        y_unvan = f" ({y_kisi.get('unvan').strip()})" if y_kisi.get("unvan", "").strip() else ""
                        y_iletisim = " / ".join([x for x in [y_kisi.get("tel", "").strip(), y_kisi.get("email", "").strip()] if x])
                        y_ek = f" [{y_iletisim}]" if y_iletisim else ""
                        yetkili_parcalar.append(f"<b>{y_ad}</b>{y_unvan}{y_ek}")
                    yetkili_satir_html = " &nbsp;•&nbsp; ".join(yetkili_parcalar)
                else:
                    yetkili_satir_html = "<span style='color: #94A3B8;'>Yok</span>"

                ust_kart_col1, ust_kart_col2 = st.columns((5.2, 1.5))
                with ust_kart_col1:
                    st.markdown(
                        f"""
                        <div style="border-left: 6px solid {kart_kenar_rengi}; padding: 12px 15px; background-color: rgba(128, 128, 128, 0.08); border-radius: 6px; margin-bottom: 6px;">
                            <h4 style="margin:0 0 5px 0;">{firma['firma_adi']} <span style="font-size:13px; color:gray;">({firma.get('il', '')} / {firma.get('ilce', '')}{ak_rozet})</span></h4>
                            <p style="margin:0; font-size: 14px;">📍 <b>Adres:</b> {firma['adres']}</p>
                            <p style="margin:4px 0 0 0; font-size: 14px;">📞 <b>Tel:</b> {firma['telefon']} &nbsp;|&nbsp; ✉️ <b>Email:</b> {firma['email']}{web_bilgi}</p>
                            <p style="margin:4px 0 0 0; font-size: 13.5px;">👤 <b>Yetkili:</b> {yetkili_satir_html}</p>
                        </div>
                        """,
                        unsafe_allow_html=True
                    )

                kalici_sunum_set = kalici_havuz_oku("sabit_havuz_sunum")
                kalici_teklif_set = kalici_havuz_oku("sabit_havuz_teklif")

                def _havuz_tick_degisti(f_id, havuz_pid, chk_key):
                    guncel_kume = kalici_havuz_oku(havuz_pid)
                    if st.session_state.get(chk_key):
                        guncel_kume.add(f_id)
                    else:
                        guncel_kume.discard(f_id)
                    kalici_havuz_kaydet(havuz_pid, guncel_kume)

                with ust_kart_col2:
                    ana_key = f"ana_rota_chk_{firma['id']}"
                    if ana_key not in st.session_state:
                        st.session_state[ana_key] = (firma["id"] in st.session_state["rota_havuzu_idleri"])
                    if st.checkbox("🗺️ Rota", key=ana_key):
                        st.session_state["rota_havuzu_idleri"].add(firma["id"])
                    else:
                        st.session_state["rota_havuzu_idleri"].discard(firma["id"])

                    s_chk_k = f"ana_sunum_chk_{firma['id']}"
                    st.session_state[s_chk_k] = (firma["id"] in kalici_sunum_set)
                    st.checkbox(
                        "🎯 Sunum",
                        key=s_chk_k,
                        on_change=_havuz_tick_degisti,
                        args=(firma["id"], "sabit_havuz_sunum", s_chk_k)
                    )

                    t_chk_k = f"ana_teklif_chk_{firma['id']}"
                    st.session_state[t_chk_k] = (firma["id"] in kalici_teklif_set)
                    st.checkbox(
                        "💰 Teklif",
                        key=t_chk_k,
                        on_change=_havuz_tick_degisti,
                        args=(firma["id"], "sabit_havuz_teklif", t_chk_k)
                    )

                    gor_etiket = "✅ Görüşüldü" if gorusuldu_mu else "Görüşüldü"
                    yeni_gor_durum = st.checkbox(gor_etiket, value=gorusuldu_mu, key=f"gor_chk_{firma['id']}")
                    if yeni_gor_durum != gorusuldu_mu:
                        supabase.table("firmalar").update({"durum": "Görüşüldü" if yeni_gor_durum else "Kaydedildi"}).eq("id", firma["id"]).execute()
                        st.cache_data.clear()
                        st.rerun()








# 20. PARÇA


                c_not, c_aksiyon = st.columns((4.5, 2.2))
                with c_not:
                    yeni_not = st.text_area("Not:", value=temiz_not_metni, key=f"not_{firma['id']}", height=75, label_visibility="collapsed", placeholder="Görüşme notu yazın...")
                with c_aksiyon:
                    b_col1, b_col2 = st.columns(2)
                    if b_col1.button("💾 Not Kaydet", key=f"btn_not_{firma['id']}", use_container_width=True):
                        birlestirilmis_not = yetkililerle_not_birlestir(yetkili_listesi_kart, yeni_not)
                        supabase.table("firmalar").update({"notlar": birlestirilmis_not}).eq("id", firma["id"]).execute()
                        st.toast("✅ Not kaydedildi!")




                    if b_col2.button("🤖 AI Özet", key=f"btn_ai_{firma['id']}", use_container_width=True):
                        with st.spinner("Yapay zeka firmayı inceliyor..."):
                            web_metin = ""
                            if firma.get("web_sitesi"):
                                try:
                                    w_url = firma["web_sitesi"] if firma["web_sitesi"].startswith("http") else "http://" + firma["web_sitesi"]
                                    r_web = requests.get(w_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
                                    web_metin = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r_web.text))[:3000]
                                except Exception:
                                    pass
                            kendi_isim = mevcut_hizmet_metni if mevcut_hizmet_metni else "Buluş Otomasyon - Endüstriyel Elektronik Tamiri, PLC Programlama/Yedekleme ve Yeni Otomasyon Projeleri"
                            ai_prompt = (
                                f"Sen üst düzey bir endüstriyel B2B satış ve saha mühendisliği stratejistisin.\n"
                                f"BENİM FİRMAM VE HİZMET DETAYLARIM:\n{kendi_isim}\n"
                                f"EK YETKİNLİĞİMİZ: Bakım ve onarım hizmetlerimizin yanı sıra, yeni otomasyon çözümleri ve özel otomasyon projeleri de geliştiriyoruz; bu özelliğimizle işletmelerin üretim ve faaliyetlerinin kesintisiz devam etmesini destekliyoruz.\n\n"
                                f"HEDEF MÜŞTERİ: {firma['firma_adi']} | {firma.get('il', '')}/{firma.get('ilce', '')} - {firma.get('adres', '')}\n"
                                f"Web İçeriği: {web_metin if web_metin else 'Web sitesi yok, firma adı ve konumundan analiz et.'}\n\n"
                                f"Lütfen şu 4 başlığı kısa ve net hazırla:\n"
                                f"1. 🎯 Müşteri Uygunluk Kararı (Ön Eleme): Üretim/makine/otomasyon kullanan bir yer mi yoksa market/ofis gibi zaman kaybı mı? Net karar ver.\n"
                                f"2. 🏭 Ne İş Yapar ve Olası Makine Parkuru:\n"
                                f"3. 🗣️ Bülent Bey İçin Hazır Satış & Tanışma Konuşması (Doğrudan Bülent - Buluş Otomasyon ağzından):\n"
                                f"4. ❓ Bülent Bey'e Özel Keşif Soruları (5-6 Adet):"
                            )
                            basarili_ai, ai_cevap = gemini_ile_yanit_uret(ai_prompt)
                            st.session_state[f"ai_ozet_{firma['id']}"] = ai_cevap if basarili_ai else f"⚠️ AI analizi alınamadı: {ai_cevap}"

                    if st.button("🗑️ Firmayı Sil", key=f"btn_sil_{firma['id']}", use_container_width=True):
                        silme_onay_penceresi([firma["id"]], f"'{firma['firma_adi']}' adlı firma")

                with st.expander("✏️ Firma Bilgilerini / Adresini Düzenle", expanded=False):
                    ed_c1, ed_c2, ed_c3 = st.columns((2, 1, 1))
                    ed_ad = ed_c1.text_input("Firma Adı:", value=firma.get("firma_adi", ""), key=f"ed_ad_{firma['id']}")
                    ed_il = ed_c2.text_input("İl:", value=firma.get("il", ""), key=f"ed_il_{firma['id']}")
                    ed_ilce = ed_c3.text_input("İlçe:", value=firma.get("ilce", ""), key=f"ed_ic_{firma['id']}")
                    ed_c4, ed_c5, ed_c6 = st.columns((2.2, 1.1, 1.3))
                    ed_adr = ed_c4.text_input("Açık Adres:", value=firma.get("adres", ""), key=f"ed_adr_{firma['id']}")
                    ed_tel = ed_c5.text_input("Telefon:", value=firma.get("telefon", ""), key=f"ed_tel_{firma['id']}")
                    ed_mail = ed_c6.text_input("E-Posta:", value=firma.get("email", ""), key=f"ed_mail_{firma['id']}")
                    if st.button("💾 Değişiklikleri Kaydet", key=f"btn_ed_{firma['id']}"):
                        u_lat, u_lon = firma.get("enlem"), firma.get("boylam")
                        if ed_adr.strip() != firma.get("adres", "").strip():
                            bul_u = tekil_harita_sorgusu(f"{ed_ad.strip()} {ed_adr.strip()}") or tekil_harita_sorgusu(ed_adr.strip())
                            if bul_u and bul_u[0].get("latitude"):
                                u_lat, u_lon = bul_u[0].get("latitude"), bul_u[0].get("longitude")
                        korunan_not_ve_yetkililer = yetkililerle_not_birlestir(yetkili_listesi_kart, temiz_not_metni)
                        supabase.table("firmalar").update({
                            "firma_adi": ed_ad.strip(),
                            "il": ed_il.strip(),
                            "ilce": ed_ilce.strip(),
                            "bolge": ed_ilce.strip(),
                            "adres": ed_adr.strip(),
                            "telefon": ed_tel.strip(),
                            "email": ed_mail.strip() or "Yok",
                            "enlem": u_lat,
                            "boylam": u_lon,
                            "notlar": korunan_not_ve_yetkililer
                        }).eq("id", firma["id"]).execute()
                        st.cache_data.clear()
                        st.success("✅ Firma bilgileri ve yetkili kayıtları korunarak güncellendi!")
                        time.sleep(0.4)
                        st.rerun()



                    st.divider()
                    st.markdown("**👤 Firma Yetkili Kişileri (Birden Fazla Ekleyebilirsiniz):**")
                    if yetkili_listesi_kart:
                        for y_idx, y_obj in enumerate(yetkili_listesi_kart):
                            yc1, yc2 = st.columns((4.5, 1))
                            yc1.markdown(f"• **{y_obj.get('ad', '')}** — {y_obj.get('unvan') or 'Ünvan Belirtilmedi'} | 📞 {y_obj.get('tel') or '-'} | ✉️ {y_obj.get('email') or '-'}")
                            if yc2.button("🗑️ Sil", key=f"del_yetkili_{firma['id']}_{y_idx}", use_container_width=True):
                                yeni_y_list = [x for i_x, x in enumerate(yetkili_listesi_kart) if i_x != y_idx]
                                guncel_n_str = yetkililerle_not_birlestir(yeni_y_list, temiz_not_metni)
                                supabase.table("firmalar").update({"notlar": guncel_n_str}).eq("id", firma["id"]).execute()
                                st.rerun()

                    yk_c1, yk_c2, yk_c3, yk_c4 = st.columns((1.5, 1.4, 1.2, 1.4))
                    yeni_y_ad = yk_c1.text_input("Adı Soyadı*:", placeholder="Örn: Ahmet Yılmaz", key=f"ny_ad_{firma['id']}")
                    yeni_y_unvan = yk_c2.text_input("Ünvan / Birim:", placeholder="Örn: Bakım Müdürü", key=f"ny_unv_{firma['id']}")
                    yeni_y_tel = yk_c3.text_input("Telefon:", placeholder="0532...", key=f"ny_tel_{firma['id']}")
                    yeni_y_mail = yk_c4.text_input("E-Posta:", placeholder="ahmet@...", key=f"ny_mail_{firma['id']}")
                    
                    
                    if st.button("➕ Yetkili Kişiyi Kaydet", key=f"btn_ekle_yetkili_{firma['id']}"):
                        if not yeni_y_ad.strip():
                            st.warning("⚠️ Lütfen en azından Yetkili Adı Soyadı kutusunu doldurun.")
                        else:
                            guncel_y_listesi = list(yetkili_listesi_kart) + [{
                                "ad": yeni_y_ad.strip(),
                                "unvan": yeni_y_unvan.strip(),
                                "tel": yeni_y_tel.strip(),
                                "email": yeni_y_mail.strip()
                            }]
                            guncel_n_str = yetkililerle_not_birlestir(guncel_y_listesi, temiz_not_metni)
                            res_y = supabase.table("firmalar").update({"notlar": guncel_n_str}).eq("id", firma["id"]).execute()
                            if res_y.data:
                                st.cache_data.clear()
                                st.success(f"✅ {yeni_y_ad.strip()} yetkili olarak eklendi!")
                                time.sleep(0.4)
                                st.rerun()


                            else:
                                st.error("⚠️ Kayıt güncellenemedi (Supabase yanıtı boş döndü).")





                if st.session_state.get(f"ai_ozet_{firma['id']}"):
                    st.info(st.session_state[f"ai_ozet_{firma['id']}"])
                st.divider()

            st.markdown("<div id='sayfa-en-alt'></div>", unsafe_allow_html=True)



# BU ASAGIDAKI KOD PDF SUNUM OLUSTURMA OZELLIGI ACILIYOR




if st.session_state["aktif_ekran"] == "sunum":
    import io
    import os
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib import colors



    components.html(
        """
        <div style="
            text-align: center;
            background: linear-gradient(90deg, #0F172A 0%, #1E293B 50%, #0F172A 100%);
            border-top: 2px solid #10B981;
            border-bottom: 2px solid #10B981;
            padding: 14px 20px;
            border-radius: 10px;
            font-family: 'Segoe UI', sans-serif;
            font-size: 28px;
            font-weight: 800;
            color: #FFFFFF;
            letter-spacing: 0.4px;
        ">💰 Kurumsal Bakım, Onarım &amp; Malzeme Fiyat Teklifi Stüdyosu</div>
        """,
        height=72
    )





    gercek_firmalar = [
        k for k in tum_kayitlar
        if k.get("durum") not in ("SabitKonum", "AlarmAjanda", "SunumArsiv") and k.get("firma_adi")
    ]

    # Kayıtlı sunum ve e-posta arşivini çek
    arsiv_kayitlari = [k for k in tum_kayitlar if k.get("durum") == "SunumArsiv"]

    with st.expander(f"🗄️ Kayıtlı Sunum & E-Posta Geçmişi ({len(arsiv_kayitlari)} Kayıt)", expanded=False):
        if not arsiv_kayitlari:
            st.info("Henüz arşive kaydedilmiş bir sunum bulunmuyor. Hazırladığınız sunumu aşağıdaki '💾 Sunumu & E-Postayı Arşive Kaydet' butonuyla saklayabilirsiniz.")
        else:
            import json
            arsiv_secenekleri = [f"{a.get('bolge', '')} | {a.get('firma_adi', '')} ({a.get('ilce', '')})" for a in arsiv_kayitlari]
            sec_arsiv_label = st.selectbox("📂 Geri Yüklenecek Eski Kaydı Seçin:", arsiv_secenekleri, key="arsiv_sec_box")
            sec_arsiv_obj = arsiv_kayitlari[arsiv_secenekleri.index(sec_arsiv_label)]

            ac1, ac2 = st.columns((3, 1))
            if ac1.button("🔄 Seçili Kaydı Ekrana Geri Yükle", type="primary", use_container_width=True, key="btn_arsiv_yukle"):
                try:
                    veri_paket = json.loads(sec_arsiv_obj.get("notlar") or "{}")
                    st.session_state["yuklenen_arsiv"] = veri_paket
                    st.success("✅ Eski sunum ve e-posta metni yüklendi!")
                    time.sleep(0.5)
                    st.rerun()
                except Exception:
                    st.error("Kayıt verisi okunamadı.")

            if ac2.button("🗑️ Kaydı Sil", use_container_width=True, key="btn_arsiv_sil"):
                supabase.table("firmalar").delete().eq("id", sec_arsiv_obj["id"]).execute()
                st.rerun()




    firma_secenekleri = ["✍️ Elle Yeni Firma Bilgisi Gir"] + [
        f"{f.get('firma_adi')} ({f.get('il', '')}/{f.get('ilce', '')})" for f in gercek_firmalar
    ]

    col_sol, col_sag = st.columns((1.1, 1.3))

    with col_sol:
        kalici_sunum_havuz_set = kalici_havuz_oku("sabit_havuz_sunum")
        secilen_sunum_havuzu = [
            f for f in gercek_firmalar
            if f.get("id") in kalici_sunum_havuz_set
        ]
        if secilen_sunum_havuzu:
            with st.container(border=True):
                sh_ust1, sh_ust2 = st.columns((3.2, 1.3))
                sh_ust1.markdown(f"**🎯 Seçilen Firmalar ({len(secilen_sunum_havuzu)} Adet) — Tıklayıp Bilgileri Yükleyin:**")
                if sh_ust2.button("🗑️ Listeyi Temizle", key="btn_sunum_havuz_sifirla", use_container_width=True):
                    kalici_havuz_kaydet("sabit_havuz_sunum", set())
                    for k_anahtar in list(st.session_state.keys()):
                        if k_anahtar.startswith("ana_sunum_chk_"):
                            st.session_state.pop(k_anahtar, None)
                    st.rerun()

                for sf_item in secilen_sunum_havuzu:
                    sf_etiket = f"{sf_item.get('firma_adi')} ({sf_item.get('il', '')}/{sf_item.get('ilce', '')})"
                    sb_c1, sb_c2 = st.columns((4.5, 0.8))
                    if sb_c1.button(f"🏢 {sf_etiket}", key=f"btn_secili_yukle_{sf_item['id']}", use_container_width=True):
                        st.session_state["sunum_ana_firma_selectbox"] = sf_etiket
                        st.session_state.pop("yuklenen_arsiv", None)
                        st.rerun()
                    if sb_c2.button("✖️", key=f"btn_secili_cikar_{sf_item['id']}", help="Bu firmayı seçilenlerden çıkar ve tikini kaldır", use_container_width=True):
                        kalici_sunum_havuz_set.discard(sf_item["id"])
                        kalici_havuz_kaydet("sabit_havuz_sunum", kalici_sunum_havuz_set)
                        st.session_state.pop(f"ana_sunum_chk_{sf_item['id']}", None)
                        st.rerun()

# buradan

        def _sunum_kutularini_sifirla():
            st.session_state.pop("yuklenen_arsiv", None)
            for anahtar_s in list(st.session_state.keys()):
                if anahtar_s.startswith("sunum_kayitli_yetkili_sec") or anahtar_s.startswith("sunum_hedef_yetkili_inp"):
                    st.session_state.pop(anahtar_s, None)
            for k_sil in ["sunum_hedef_firma_inp", "sunum_hedef_konum_inp", "sunum_giris_metni_inp", "sunum_ozel_not_inp", "karizmatik_mail_metin", "sunum_crm_not_kutusu", "mail_konu_kutu"]:
                st.session_state.pop(k_sil, None)

        st.subheader("1️⃣ Hedef Müşteri & Kapsam Seçimi")
        secilen_etiket = st.selectbox(
            "🏢 CRM'den Firma Seçin veya Elle Girin:",
            firma_secenekleri,
            key="sunum_ana_firma_selectbox",
            on_change=_sunum_kutularini_sifirla
        )

        yuklenen = st.session_state.get("yuklenen_arsiv", {})

        varsayilan_firma_ad = ""
        varsayilan_konum = ""
        secili_firma_yetkilileri = []
        secili_firma_crm_notu = ""
        secili_firma_tel = "Yok"
        secili_firma_email = "Yok"
        secili_firma_adres = ""
        sec_f_obj = None

        if secilen_etiket != "✍️ Elle Yeni Firma Bilgisi Gir":
            idx_f = firma_secenekleri.index(secilen_etiket) - 1
            sec_f_obj = gercek_firmalar[idx_f]
            varsayilan_firma_ad = sec_f_obj.get("firma_adi", "")
            varsayilan_konum = f"{sec_f_obj.get('ilce', '')} / {sec_f_obj.get('il', '')}".strip(" /")
            secili_firma_tel = sec_f_obj.get("telefon") or "Yok"
            secili_firma_email = sec_f_obj.get("email") or "Yok"
            secili_firma_adres = sec_f_obj.get("adres") or ""
            secili_firma_yetkilileri, secili_firma_crm_notu = nottan_yetkilileri_ayir(sec_f_obj.get("notlar"))




        if yuklenen:
            varsayilan_firma_ad = yuklenen.get("firma_adi", varsayilan_firma_ad)
            varsayilan_konum = yuklenen.get("konum", varsayilan_konum)
            if yuklenen.get("yetkili_listesi"):
                secili_firma_yetkilileri = yuklenen.get("yetkili_listesi")
            elif yuklenen.get("yetkili") and yuklenen.get("yetkili") != "Bakım, Onarım ve Yönetim Birimi":
                secili_firma_yetkilileri = [{"ad": yuklenen.get("yetkili"), "unvan": "", "tel": "", "email": ""}]
            if yuklenen.get("crm_notu") is not None:
                secili_firma_crm_notu = yuklenen.get("crm_notu")

        # Her firma için benzersiz anahtar kullanarak eski firmanın yetkili listesinin kesinlikle karışmamasını sağla
        firma_benzersiz_kod = ascii_normalize(varsayilan_firma_ad or secilen_etiket)[:25] or "elle"

        secilen_yetkili_hazir = ""
        sec_y_etiket = "yok"
        if secili_firma_yetkilileri:
            y_secenekler = [
                f"{y.get('ad', '')} ({y.get('unvan')})" if y.get("unvan") else y.get("ad", "")
                for y in secili_firma_yetkilileri
            ] + ["✍️ Farklı Bir Yetkili / Birim Yaz"]
            sec_y_etiket = st.selectbox(
                "👤 Kayıtlı Yetkili Kişi Seçin:",
                y_secenekler,
                key=f"sunum_kayitli_yetkili_sec_{firma_benzersiz_kod}"
            )
            if sec_y_etiket != "✍️ Farklı Bir Yetkili / Birim Yaz":
                sec_y_obj = secili_firma_yetkilileri[y_secenekler.index(sec_y_etiket)]
                secilen_yetkili_hazir = sec_y_obj.get("ad", "")
        else:
            secilen_yetkili_hazir = yuklenen.get("yetkili", "Bakım, Onarım ve Yönetim Birimi") if yuklenen else "Bakım, Onarım ve Yönetim Birimi"

        if yuklenen and yuklenen.get("yetkili"):
            varsayilan_yetkili = yuklenen.get("yetkili")
        elif sec_y_etiket == "✍️ Farklı Bir Yetkili / Birim Yaz":
            varsayilan_yetkili = ""
        else:
            varsayilan_yetkili = secilen_yetkili_hazir if secilen_yetkili_hazir else "Bakım, Onarım ve Yönetim Birimi"

        yetkili_input_key = f"sunum_hedef_yetkili_inp_{firma_benzersiz_kod}_{ascii_normalize(sec_y_etiket)[:20]}"
        hedef_yetkili = st.text_input(
            "👤 Hitap Edilecek Yetkili / Birim:",
            value=varsayilan_yetkili,
            key=yetkili_input_key,
            placeholder="Listeden seçin veya doğrudan elle yazın..."
        )

        varsayilan_giris_metni = yuklenen.get("giris_metni") if yuklenen else (
            "Buluş Otomasyon olarak hedefimiz; işletmenizin üretim faaliyetlerini kesintisiz sürdürmesini "
            "ve maksimum verimlilikle çalışmasını sağlamaktır. Endüstriyel makina ve tezgahlarınızın "
            "elektronik kart, motor sürücü ve PLC sistemlerinin bakım, onarım ve testlerini en hızlı "
            "şekilde gerçekleştirerek üretim duruşlarınızı ve maliyet kayıplarınızı en aza indiriyoruz."
        )
        varsayilan_ozel_not = yuklenen.get("ozel_not", "") if yuklenen else ""

        hedef_firma = st.text_input("🏭 Hedef Firma Adı:", value=varsayilan_firma_ad, placeholder="Örn: ABC Metal Sanayi A.Ş.", key=f"sunum_hedef_firma_inp_{firma_benzersiz_kod}")
        hedef_konum = st.text_input("📍 Firma Lokasyonu:", value=varsayilan_konum, placeholder="Örn: Tuzla / İstanbul", key=f"sunum_hedef_konum_inp_{firma_benzersiz_kod}")




        if secilen_etiket == "✍️ Elle Yeni Firma Bilgisi Gir":
            with st.expander("💾 Bu Yeni Firmayı CRM Üst Klasörüne Kaydet", expanded=False):
                st.caption("Elle yazdığınız bu firmayı sol menüdeki bir Üst Klasöre (Ana Klasör) doğrudan kaydedebilirsiniz:")
                sunum_ust_kl_map = {
                    "Kaydedildi": "📁 Kayıtlı Firmalar",
                    "Görüşüldü": "🤝 Görüşülen Firmalar"
                }
                for okl in ozel_ana_klasorler:
                    sunum_ust_kl_map[okl] = f"🗂️ {okl}"

                s_kl_kodlar = list(sunum_ust_kl_map.keys())
                s_kl_varsayilan = 0
                if st.session_state.get("sunum_son_ust_kl") in s_kl_kodlar:
                    s_kl_varsayilan = s_kl_kodlar.index(st.session_state["sunum_son_ust_kl"])

                sk_c1, sk_c2 = st.columns((1.6, 1.4))
                sec_sunum_ust_kl = sk_c1.selectbox(
                    "📂 Kaydedilecek Üst Klasör:",
                    s_kl_kodlar,
                    index=s_kl_varsayilan,
                    format_func=lambda x: sunum_ust_kl_map.get(x, x),
                    key="sunum_ust_kl_sec"
                )
                yeni_sunum_ust_kl = sk_c2.text_input("Veya Yeni Üst Klasör Adı:", placeholder="Örn: Sunum Gönderilenler", key="sunum_yeni_ust_kl")

                sk_det1, sk_det2 = st.columns(2)
                s_firma_tel = sk_det1.text_input("📞 Telefon (İsteğe Bağlı):", placeholder="Örn: 0216 393 14 04", key="sunum_f_tel")
                s_firma_mail = sk_det2.text_input("✉️ E-Posta (İsteğe Bağlı):", placeholder="Örn: info@firma.com", key="sunum_f_mail")
                s_firma_adr = st.text_input("🏢 Açık Adres (İsteğe Bağlı):", placeholder="Örn: Aydınlı Mah. Tuzla / İstanbul", key="sunum_f_adr")

                if st.button("💾 Firmayı Seçili Üst Klasöre Kaydet", type="primary", use_container_width=True, key="btn_sunum_firma_kaydet"):
                    if not hedef_firma.strip():
                        st.warning("⚠️ Önce yukarıdaki '🏭 Hedef Firma Adı' kutusunu doldurun.")
                    else:
                        hedef_durum_kodu = yeni_sunum_ust_kl.strip() if yeni_sunum_ust_kl.strip() else sec_sunum_ust_kl
                        if yeni_sunum_ust_kl.strip() and hedef_durum_kodu not in ("Kaydedildi", "Görüşüldü", "SabitKonum", "AlarmAjanda", "SunumArsiv"):
                            if hedef_durum_kodu not in ozel_ana_klasorler:
                                ozel_ana_klasorler.append(hedef_durum_kodu)
                                ana_klasorleri_kaydet(ozel_ana_klasorler)
                            st.session_state["sunum_son_ust_kl"] = hedef_durum_kodu

                        # Lokasyondan (Örn: Tuzla / İstanbul) İl ve İlçe bilgisini ayır
                        parca_konum = [p.strip() for p in hedef_konum.split("/") if p.strip()]
                        if len(parca_konum) >= 2:
                            kayit_ilce, kayit_il = tr_capitalize(parca_konum[0]), tr_capitalize(parca_konum[1])
                        elif len(parca_konum) == 1:
                            kayit_ilce, kayit_il = "Merkez", tr_capitalize(parca_konum[0])
                        else:
                            kayit_ilce, kayit_il = "Merkez", "Diğer"

                        # Adres girildiyse harita koordinatını da otomatik bul
                        f_lat, f_lon = None, None
                        arama_sorgu = f"{hedef_firma.strip()} {s_firma_adr.strip() or hedef_konum.strip()}".strip()
                        if arama_sorgu:
                            harita_bul = tekil_harita_sorgusu(arama_sorgu)
                            if harita_bul and harita_bul[0].get("latitude"):
                                f_lat, f_lon = harita_bul[0].get("latitude"), harita_bul[0].get("longitude")

                        yeni_crm_firma = {
                            "place_id": f"sunum_manuel_{ascii_normalize(hedef_firma)}_{ascii_normalize(kayit_ilce)}",
                            "firma_adi": hedef_firma.strip(),
                            "kategori_basligi": kayit_il,
                            "bolge": kayit_ilce,
                            "il": kayit_il,
                            "ilce": kayit_ilce,
                            "alt_klasor": "Genel",
                            "telefon": s_firma_tel.strip() or "Yok",
                            "email": s_firma_mail.strip() or "Yok",
                            "adres": s_firma_adr.strip() or (hedef_konum.strip() or f"{kayit_ilce}/{kayit_il}"),
                            "web_sitesi": "",
                            "enlem": f_lat,
                            "boylam": f_lon,

                            "durum": hedef_durum_kodu,
                            "notlar": yetkililerle_not_birlestir(
                                [{"ad": hedef_yetkili.strip(), "unvan": "", "tel": s_firma_tel.strip(), "email": s_firma_mail.strip()}]
                                if hedef_yetkili.strip() and hedef_yetkili.strip() != "Bakım, Onarım ve Yönetim Birimi" else [],
                                ""
                            )
                        }

                        supabase.table("firmalar").upsert([yeni_crm_firma], on_conflict="place_id").execute()
                        klasor_gorunen = sunum_ust_kl_map.get(hedef_durum_kodu, hedef_durum_kodu)
                        st.success(f"✅ '{hedef_firma.strip()}' firması doğrudan sol menüdeki '{klasor_gorunen}' üst klasörüne kaydedildi!")
                        time.sleep(0.8)
                        st.rerun()




        giris_metni_duzenle = st.text_area(
            "📝 Ana Tanıtım / Giriş Metni:",
            value=varsayilan_giris_metni,
            height=115
        )




        st.markdown("**🛠️ Sunumda Öne Çıkarılacak Çözüm Alanları:**")
        hizmet_havuzu = {
            "Endüstriyel Elektronik Kart Tamiri": "CNC Server, İndüksiyon Makinesi, Kompresör, İstif/Forklift ve Güç Kartlarının marka bağımsız garantili onarımı.",
            "AC/DC, Servo Motor & Sürücü Tamiri": "Siemens Sinamics, Yaskawa, ABB, Fanuc, Omron, Schneider, Mitsubishi, Lenze, Sew, Indramat sürücü ve servo motor onarımı.",
            "PLC, Operatör Paneli (HMI) & Veri Kurtarma": "%99 başarı oranıyla PLC program yedekleme, hafıza çipi kurtarma, sürücü parametre yedekleme ve panel onarımı.",
            "Yeni Otomasyon Projeleri & Makine Revizyonu": "Üretim hatlarının kesintisiz ve maksimum verimlilikle çalışması için anahtar teslim otomasyon ve robotik çözümler.",
            "Periyodik Bakım & 7/24 Acil Teknik Destek": "Üretim duruşlarını önleyen koruyucu bakım planlaması ve 7/24 kesintisiz teknik servis güvencesi."
        }
        secilen_hizmetler = []
        for h_baslik in hizmet_havuzu.keys():
            if st.checkbox(h_baslik, value=True, key=f"sunum_chk_{h_baslik}"):
                secilen_hizmetler.append(h_baslik)

        ozel_not = st.text_area(
            "📝 Firmaya Özel Teknik Not / Mesaj (İsteğe Bağlı):",
            value=varsayilan_ozel_not,
            height=90,
            placeholder="Örn: Görüşmemizde belirttiğiniz üretim hattındaki sürücü ve kart revizyonu için teknik çözüm özetimizdir..."
        )






        pdf_yazi_olcek = st.select_slider(
            "🔠 PDF Yazı Boyutu Ayarı:",
            options=["Küçük (-1)", "Normal (Eski)", "Büyük (+1 Kademe)", "Çok Büyük (+2 Kademe)"],
            value="Büyük (+1 Kademe)"
        )
        font_fark = {"Küçük (-1)": -1.0, "Normal (Eski)": 0.0, "Büyük (+1 Kademe)": 1.5, "Çok Büyük (+2 Kademe)": 2.5}[pdf_yazi_olcek]



# buradan baslar

    with col_sag:
        st.subheader("2️⃣ Dosya Formatı, Önizleme & İndirme")
        ust_sec_col, ust_btn_col = st.columns((2.2, 1.1))
        with ust_sec_col:
            dosya_formati = st.radio(
                "📄 Belge Formatı Seçin:",
                ["📕 PDF Dosyası (.pdf)", "📘 Word Dosyası (.docx)"],
                horizontal=True
            )
        with ust_btn_col:
            st.write("")
            ust_indir_yeri = st.empty()


        gorunen_firma = re.sub(r"\s*\[AI\]\s*", "", hedef_firma, flags=re.IGNORECASE).strip() if hedef_firma.strip() else "Değerli İş Ortağımız"
        yetkili_temiz = hedef_yetkili.strip()
        if not yetkili_temiz:
            hitap_metni = "Sayın Yetkili"
        elif yetkili_temiz.lower().startswith("sayın "):
            hitap_metni = yetkili_temiz
        else:
            hitap_metni = f"Sayın {yetkili_temiz}"


        konum_etiket = f" ({hedef_konum})" if hedef_konum else ""
        onizleme_logo_url = "https://github.com/bg05/musteri-bulucu/blob/main/yuvarlak_logo.png?raw=true"
        onizleme_logo_html = f'<img src="{onizleme_logo_url}" width="54" height="54" style="border-radius: 50%; flex-shrink: 0; display: block;" />'
        import urllib.parse
        onizleme_harita_url = "https://www.google." + "com/maps/search/?api=1&query=" + urllib.parse.quote("Buluş Otomasyon Aydıntepe Mah. Coşkun Sok. No:21 Tuzla İstanbul")


        if "Word" in dosya_formati:
            w_hizmet_html = ""
            for hb in secilen_hizmetler:
                w_hizmet_html += f'<div style="background: #F8FAFC; border-left: 4px solid #0284C7; padding: 10px 14px; border-radius: 4px; margin-bottom: 8px;"><div style="font-weight: 700; color: #0369A1; font-size: 14px;">• {hb}</div><div style="color: #334155; font-size: 12.5px; margin-top: 3px;">{hizmet_havuzu[hb]}</div></div>'

            w_not_html = ""
            if ozel_not.strip():
                w_not_html = f'<div style="background: #FEF9C3; border-left: 4px solid #EAB308; padding: 10px 14px; border-radius: 4px; margin-top: 10px; color: #854D0E; font-size: 13px;"><b>📌 İşletmenize Özel Teknik Notumuz:</b><br>{ozel_not.strip()}</div>'

            st.markdown(
                f"""
<div style="background: #FFFFFF; color: #0F172A; border: 1px solid #CBD5E1; border-radius: 8px; padding: 26px; box-shadow: 0 8px 20px rgba(0,0,0,0.25);">
<div style="display: flex; align-items: center; gap: 14px; border-bottom: 2px solid #0284C7; padding-bottom: 12px; margin-bottom: 16px;">
{onizleme_logo_html}
<div>
<div style="font-size: 20px; font-weight: 800; color: #0F172A;">BULUŞ OTOMASYON</div>
<div style="font-size: 10.5px; color: #0284C7; letter-spacing: 1px; font-weight: 700;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</div>
<div style="font-size: 11px; color: #64748B; margin-top: 2px;">Marka Bağımsız Garantili Onarım • %99 PLC Program Yedekleme Başarısı • Hızlı Test & Teslimat</div>

</div>
</div>

<div style="font-size: 16px; font-weight: 700; color: #0F172A; margin-bottom: 2px;">{gorunen_firma}{konum_etiket}</div>
<div style="font-size: 14px; font-weight: 600; color: #0284C7; margin-bottom: 12px;">{hitap_metni}</div>
<p style="font-size: 13px; color: #334155; line-height: 1.55; margin-bottom: 14px;">{giris_metni_duzenle}</p>
<div style="font-size: 13px; font-weight: 800; color: #0F172A; border-bottom: 1px solid #E2E8F0; padding-bottom: 4px; margin-bottom: 10px;">UZMANLIK VE ÇÖZÜM ALANLARIMIZ</div>
{w_hizmet_html}
{w_not_html}
<div style="margin-top: 16px; padding: 12px; background: #F1F5F9; border-top: 2px solid #0F172A; font-size: 12px; color: #1E293B;">
<div style="font-weight: 700; color: #0F172A;">7/24 TEKNİK DESTEK & İLETİŞİM | Bülent Görgü</div>
<div>GSM: 0(536) 887 27 25 &nbsp;|&nbsp; Tel: 0(216) 393 14 04 &nbsp;|&nbsp; E-Posta: bulent@bulusotomasyon.com</div>
<div style="font-size: 11px; color: #64748B; margin-top: 2px;"><a href="{onizleme_harita_url}" target="_blank" rel="noopener noreferrer" style="color: #64748B; text-decoration: none;">📍 Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL</a> | <a href="https://bulusotomasyon.com" target="_blank" rel="noopener noreferrer" style="color: #0284C7; text-decoration: none;">https://bulusotomasyon.com</a></div>


</div>
</div>
""",
                unsafe_allow_html=True
            )
        else:
            hizmet_kartlari_html = ""
            for hb in secilen_hizmetler:
                hizmet_kartlari_html += f'<div style="background: rgba(15, 23, 42, 0.85); border-left: 3px solid #00E5FF; padding: 10px 14px; border-radius: 6px; margin-bottom: 8px;"><div style="font-weight: 700; color: #38BDF8; font-size: 14px;">🔹 {hb}</div><div style="color: #CBD5E1; font-size: 12.5px; margin-top: 3px;">{hizmet_havuzu[hb]}</div></div>'

            ozel_not_html = ""
            if ozel_not.strip():
                ozel_not_html = f'<div style="background: rgba(250, 204, 21, 0.12); border: 1px solid rgba(250, 204, 21, 0.4); padding: 10px 12px; border-radius: 6px; margin-top: 10px; color: #FEF08A; font-size: 13px;"><b>📌 İşletmenize Özel Notumuz:</b> {ozel_not.strip()}</div>'

            st.markdown(
                f"""
<div style="background: linear-gradient(145deg, #0F172A 0%, #1E293B 100%); border: 1px solid rgba(0, 229, 255, 0.35); border-radius: 14px; padding: 22px; box-shadow: 0 10px 25px rgba(0,0,0,0.4);">
<div style="display: flex; align-items: center; gap: 12px; border-bottom: 1px solid rgba(255,255,255,0.12); padding-bottom: 12px; margin-bottom: 14px;">
{onizleme_logo_html}
<div>
<div style="font-size: 20px; font-weight: 800; color: #FFFFFF;">BULUŞ OTOMASYON</div>
<div style="font-size: 10.5px; color: #00E5FF; letter-spacing: 1.2px; font-weight: 700;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</div>
<div style="font-size: 10.5px; color: #CBD5E1; margin-top: 3px;">Marka Bağımsız Garantili Onarım • %99 PLC Program Yedekleme Başarısı • Hızlı Test & Teslimat</div>
</div>
</div>

<div style="font-size: 16px; font-weight: 700; color: #F8FAFC; margin-bottom: 4px;">{gorunen_firma}{konum_etiket}</div>
<div style="font-size: 14px; font-weight: 600; color: #38BDF8; margin-bottom: 12px;">{hitap_metni}</div>
<p style="font-size: 13px; color: #E2E8F0; line-height: 1.55; margin-bottom: 14px;">{giris_metni_duzenle}</p>
{hizmet_kartlari_html}
{ozel_not_html}
<div style="margin-top: 16px; padding-top: 12px; border-top: 1px solid rgba(255,255,255,0.12); font-size: 12px; color: #CBD5E1;">
<div style="display: flex; justify-content: space-between;">
<div><b>Bülent Görgü</b> | GSM: 0(536) 887 27 25</div>
<div>Tel: 0(216) 393 14 04 | bulent@bulusotomasyon.com</div>
</div>
<div style="font-size: 11px; color: #94A3B8; margin-top: 4px;"><a href="{onizleme_harita_url}" target="_blank" rel="noopener noreferrer" style="color: #94A3B8; text-decoration: none;">📍 Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL</a> | <a href="https://bulusotomasyon.com" target="_blank" rel="noopener noreferrer" style="color: #38BDF8; text-decoration: none;">https://bulusotomasyon.com</a></div>

</div>

</div>
""",
                unsafe_allow_html=True
            )

        st.markdown("<br>", unsafe_allow_html=True)

        def yuvarlak_logo_hazirla():
            if not os.path.exists("logo.png"):
                return None
            from PIL import Image, ImageDraw, ImageFilter
            boyut = 300
            tuval = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            parlama = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            ImageDraw.Draw(parlama).ellipse((24, 24, boyut - 24, boyut - 24), fill=(0, 229, 255, 140))
            parlama = parlama.filter(ImageFilter.GaussianBlur(14))
            tuval = Image.alpha_composite(tuval, parlama)

            beyaz_zemin = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            ImageDraw.Draw(beyaz_zemin).ellipse((36, 36, boyut - 36, boyut - 36), fill=(255, 255, 255, 255))
            tuval = Image.alpha_composite(tuval, beyaz_zemin)

            ham_logo = Image.open("logo.png").convert("RGBA")
            ic_boyut = 200
            ham_logo = ham_logo.resize((ic_boyut, ic_boyut), Image.Resampling.LANCZOS)
            maske = Image.new("L", (ic_boyut, ic_boyut), 0)
            ImageDraw.Draw(maske).ellipse((0, 0, ic_boyut, ic_boyut), fill=255)
            ofset = (boyut - ic_boyut) // 2
            tuval.paste(ham_logo, (ofset, ofset), maske)

            cerceve = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            ImageDraw.Draw(cerceve).ellipse((36, 36, boyut - 36, boyut - 36), outline=(0, 229, 255, 255), width=8)
            tuval = Image.alpha_composite(tuval, cerceve)

            logo_tampon = io.BytesIO()
            tuval.save(logo_tampon, format="PNG")
            logo_tampon.seek(0)
            return logo_tampon
        def kurumsal_pdf_olustur():
            from reportlab.lib.utils import ImageReader
            import textwrap
            tampon = io.BytesIO()
            c = canvas.Canvas(tampon, pagesize=A4)
            genislik, yukseklik = A4

            font_normal = "Helvetica"
            font_kalin = "Helvetica-Bold"
            olasi_fontlar = [
                ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
                ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            ]
            for f_reg, f_bld in olasi_fontlar:
                if os.path.exists(f_reg) and os.path.exists(f_bld):
                    pdfmetrics.registerFont(TTFont("TRFont", f_reg))
                    pdfmetrics.registerFont(TTFont("TRFontBold", f_bld))
                    font_normal = "TRFont"
                    font_kalin = "TRFontBold"
                    break

            c.setFillColor(colors.HexColor("#0F172A"))
            c.rect(0, yukseklik - 105, genislik, 105, fill=1, stroke=0)

            logo_buf = yuvarlak_logo_hazirla()
            if logo_buf:
                c.drawImage(ImageReader(logo_buf), 68, yukseklik - 80, width=56, height=56, mask="auto")

            c.setFillColor(colors.white)
            c.setFont(font_kalin, 20)
            c.drawString(136, yukseklik - 46, "BULUŞ OTOMASYON")
            c.setFillColor(colors.HexColor("#00E5FF"))
            c.setFont(font_kalin, 9)
            c.drawString(136, yukseklik - 63, "ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ")
            c.setFillColor(colors.HexColor("#CBD5E1"))
            c.setFont(font_normal, 8.2)
            c.drawString(136, yukseklik - 80, "Marka Bağımsız Garantili Onarım  •  %99 PLC Program Yedekleme Başarısı  •  Hızlı Test & Teslimat")


            f_firma = 14 + font_fark
            f_hitap = 11 + font_fark
            f_giris = 10 + font_fark
            f_bolum = 12 + font_fark
            f_kart_baslik = 10.5 + font_fark
            f_kart_aciklama = 9 + font_fark
            satir_genislik = int(88 - (font_fark * 6))
            satir_aralik = 13 + font_fark

            y = yukseklik - 138
            c.setFillColor(colors.HexColor("#0F172A"))
            c.setFont(font_kalin, f_firma)
            c.drawString(42, y, f"{gorunen_firma}{konum_etiket}")
            y -= (18 + font_fark)
            c.setFillColor(colors.HexColor("#0284C7"))
            c.setFont(font_kalin, f_hitap)
            c.drawString(42, y, hitap_metni)

            y -= (24 + font_fark)
            c.setFillColor(colors.HexColor("#334155"))
            c.setFont(font_normal, f_giris)
            giris_metni = giris_metni_duzenle.strip()
            for sat in textwrap.wrap(giris_metni, width=int(86 - (font_fark * 5))):
                c.drawString(42, y, sat)
                y -= (15 + font_fark)

            y -= 10
            c.setFillColor(colors.HexColor("#0F172A"))
            c.setFont(font_kalin, f_bolum)
            c.drawString(42, y, "UZMANLIK VE ÇÖZÜM ALANLARIMIZ")
            c.setStrokeColor(colors.HexColor("#0284C7"))
            c.setLineWidth(1.5)
            c.line(42, y - 5, genislik - 42, y - 5)
            y -= (22 + font_fark)

            for hb in secilen_hizmetler:
                aciklama_satirlari = textwrap.wrap(hizmet_havuzu[hb], width=satir_genislik)
                kutu_yukseklik = 24 + font_fark + (len(aciklama_satirlari) * satir_aralik)
                c.setFillColor(colors.HexColor("#F1F5F9"))
                c.roundRect(42, y - kutu_yukseklik + 12, genislik - 84, kutu_yukseklik, 5, fill=1, stroke=0)
                c.setFillColor(colors.HexColor("#0369A1"))
                c.setFont(font_kalin, f_kart_baslik)
                c.drawString(52, y - 2, f"• {hb}")
                c.setFillColor(colors.HexColor("#334155"))
                c.setFont(font_normal, f_kart_aciklama)
                satir_y = y - (16 + font_fark)
                for sat in aciklama_satirlari:
                    c.drawString(60, satir_y, sat)
                    satir_y -= satir_aralik
                y -= (kutu_yukseklik + 9)

            if ozel_not.strip():
                y -= 4
                not_satirlari = textwrap.wrap(ozel_not.strip(), width=satir_genislik)
                not_kutu_yukseklik = 24 + font_fark + (len(not_satirlari) * satir_aralik)
                c.setFillColor(colors.HexColor("#FEF9C3"))
                c.roundRect(42, y - not_kutu_yukseklik + 12, genislik - 84, not_kutu_yukseklik, 5, fill=1, stroke=0)
                c.setFillColor(colors.HexColor("#854D0E"))
                c.setFont(font_kalin, f_kart_aciklama + 0.5)
                c.drawString(52, y - 4, "İşletmenize Özel Teknik Notumuz:")
                c.setFont(font_normal, f_kart_aciklama)
                not_y = y - (18 + font_fark)
                for sat in not_satirlari:
                    c.drawString(52, not_y, sat)
                    not_y -= satir_aralik
                y -= (not_kutu_yukseklik + 9)

            c.setFillColor(colors.HexColor("#0F172A"))
            c.rect(0, 0, genislik, 68, fill=1, stroke=0)
            c.setFillColor(colors.HexColor("#00E5FF"))
            c.setFont(font_kalin, 10)
            c.drawString(42, 44, "7/24 TEKNİK DESTEK & İLETİŞİM  |  Bülent Görgü")
            c.setFillColor(colors.white)
            c.setFont(font_normal, 9.5)
            c.drawString(42, 27, "GSM: 0(536) 887 27 25   |   Tel: 0(216) 393 14 04   |   E-Posta: bulent@bulusotomasyon.com")
           
            import urllib.parse
            c.setFillColor(colors.HexColor("#94A3B8"))
            c.setFont(font_normal, 8.5)
            adres_yazi_pdf = "Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL  |  https://bulusotomasyon.com"
            c.drawString(42, 12, adres_yazi_pdf)
            harita_url_pdf = "https://www.google." + "com/maps/search/?api=1&query=" + urllib.parse.quote("Buluş Otomasyon Aydıntepe Mah. Coşkun Sok. No:21 Tuzla İstanbul")
            c.linkURL(harita_url_pdf, (42, 8, 385, 22), relative=0)
            c.linkURL("https://bulusotomasyon.com", (395, 8, 535, 22), relative=0)
           

            c.save()

            tampon.seek(0)
            return tampon
        def kurumsal_word_olustur():   # bu kod blogunun altına
            from docx import Document
            from docx.shared import Pt, RGBColor, Inches
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            from docx.enum.table import WD_ALIGN_VERTICAL


            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn

            doc = Document()
            stil = doc.styles['Normal']
            stil.font.name = 'Segoe UI'

            for section in doc.sections:
                section.top_margin = Inches(0.5)
                section.bottom_margin = Inches(0.5)
                section.left_margin = Inches(0.6)
                section.right_margin = Inches(0.6)

            def hucre_stili_uygula(cell, dolgu_hex, sol_cizgi_hex=None, alt_cizgi_hex=None, ust_cizgi_hex=None):
                tcPr = cell._tc.get_or_add_tcPr()
                if dolgu_hex:
                    shd = OxmlElement('w:shd')
                    shd.set(qn('w:val'), 'clear')
                    shd.set(qn('w:color'), 'auto')
                    shd.set(qn('w:fill'), dolgu_hex)
                    tcPr.append(shd)

                tcBorders = OxmlElement('w:tcBorders')
                for yon, renk in [('top', ust_cizgi_hex), ('bottom', alt_cizgi_hex), ('left', sol_cizgi_hex), ('right', None)]:
                    el = OxmlElement(f'w:{yon}')
                    if renk:
                        el.set(qn('w:val'), 'single')
                        el.set(qn('w:sz'), '24' if yon == 'left' else '16')
                        el.set(qn('w:space'), '0')
                        el.set(qn('w:color'), renk)
                    else:
                        el.set(qn('w:val'), 'none')
                    tcBorders.append(el)
                tcPr.append(tcBorders)

                tcMar = OxmlElement('w:tcMar')
                for m_yon, dgr in [('top', '110'), ('bottom', '110'), ('left', '160'), ('right', '140')]:
                    m_el = OxmlElement(f'w:{m_yon}')
                    m_el.set(qn('w:w'), dgr)
                    m_el.set(qn('w:type'), 'dxa')
                    tcMar.append(m_el)
                tcPr.append(tcMar)



            # Word Studio'nun tablo sütunlarını %50-%50 bölmesini tamamen aşmak için
            # Yüksek çözünürlüklü (2160x320 px - 300 DPI) tek parça kurumsal antet görseli oluştur
            from PIL import Image, ImageDraw, ImageFont

            antet_w, antet_h = 2160, 320
            antet_img = Image.new("RGBA", (antet_w, antet_h), (255, 255, 255, 255))
            ciz = ImageDraw.Draw(antet_img)

            # Logoyu yazıya yakın, temas etmeyecek şekilde ve dikeyde yukarı hizalı yerleştir
            logo_buf = yuvarlak_logo_hazirla()
            if logo_buf:
                logo_im = Image.open(logo_buf).convert("RGBA").resize((215, 215), Image.Resampling.LANCZOS)
                antet_img.paste(logo_im, (270, 14), logo_im)

            # Fontları yükle
            f_path_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            f_path_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
            if not os.path.exists(f_path_bold):
                f_path_bold = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
                f_path_reg = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"

            if os.path.exists(f_path_bold):
                fnt_ana = ImageFont.truetype(f_path_bold, 88)
                fnt_alt1 = ImageFont.truetype(f_path_bold, 30)
                fnt_alt2 = ImageFont.truetype(f_path_reg, 27)
            else:
                fnt_ana = ImageFont.load_default()
                fnt_alt1 = ImageFont.load_default()
                fnt_alt2 = ImageFont.load_default()

            # Yazıları logo ile bir bütün halinde sayfada ortala
            merkez_x = 1185
            ciz.text((merkez_x, 86), "BULUŞ OTOMASYON", fill=(15, 23, 42, 255), font=fnt_ana, anchor="mm")
            ciz.text((merkez_x, 162), "ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ", fill=(2, 132, 199, 255), font=fnt_alt1, anchor="mm")
            ciz.text((merkez_x, 214), "Marka Bağımsız Garantili Onarım  •  %99 PLC Program Yedekleme Başarısı  •  Hızlı Test & Teslimat", fill=(71, 85, 105, 255), font=fnt_alt2, anchor="mm")
            

            # Altına kurumsal turkuaz çizgi çek
            ciz.rectangle([(0, antet_h - 10), (antet_w, antet_h)], fill=(2, 132, 199, 255))

            antet_tampon = io.BytesIO()
            antet_img.save(antet_tampon, format="PNG")
            antet_tampon.seek(0)

            p_antet = doc.add_paragraph()
            p_antet.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_antet.paragraph_format.space_before = Pt(0)
            p_antet.paragraph_format.space_after = Pt(6)
            p_antet.add_run().add_picture(antet_tampon, width=Inches(7.2))








            p_firma = doc.add_paragraph()
            p_firma.paragraph_format.space_before = Pt(12)
            p_firma.paragraph_format.space_after = Pt(2)
            rf = p_firma.add_run(f"{gorunen_firma}{konum_etiket}")
            rf.bold = True
            rf.font.size = Pt(14 + font_fark)
            rf.font.color.rgb = RGBColor(15, 23, 42)

            p_hitap = doc.add_paragraph()
            p_hitap.paragraph_format.space_after = Pt(8)
            rh = p_hitap.add_run(hitap_metni)
            rh.bold = True
            rh.font.size = Pt(11 + font_fark)
            rh.font.color.rgb = RGBColor(2, 132, 199)

            p_giris = doc.add_paragraph()
            p_giris.paragraph_format.line_spacing = 1.2
            p_giris.paragraph_format.space_after = Pt(12)
            rg = p_giris.add_run(
                "Buluş Otomasyon olarak hedefimiz; işletmenizin üretim faaliyetlerini kesintisiz sürdürmesini "
                "ve maksimum verimlilikle çalışmasını sağlamaktır. Endüstriyel makina ve tezgahlarınızın "
                "elektronik kart, motor sürücü ve PLC sistemlerinin bakım, onarım ve testlerini en hızlı "
                "şekilde gerçekleştirerek üretim duruşlarınızı ve maliyet kayıplarınızı en aza indiriyoruz."
            )
            rg.font.size = Pt(10 + font_fark)
            rg.font.color.rgb = RGBColor(51, 65, 85)

            p_uzmanlik = doc.add_paragraph()
            p_uzmanlik.paragraph_format.space_after = Pt(6)
            ru = p_uzmanlik.add_run("UZMANLIK VE ÇÖZÜM ALANLARIMIZ")
            ru.bold = True
            ru.font.size = Pt(12 + font_fark)
            ru.font.color.rgb = RGBColor(15, 23, 42)

            for hb in secilen_hizmetler:
                tbl = doc.add_table(rows=1, cols=1)
                tbl.autofit = False
                tbl.columns[0].width = Inches(7.2)
                c_kart = tbl.cell(0, 0)
                hucre_stili_uygula(c_kart, "F8FAFC", sol_cizgi_hex="0284C7")
                p_k = c_kart.paragraphs[0]
                p_k.paragraph_format.space_after = Pt(0)
                p_k.paragraph_format.line_spacing = 1.15

                rb = p_k.add_run(f"• {hb}\n")
                rb.bold = True
                rb.font.size = Pt(10.5 + font_fark)
                rb.font.color.rgb = RGBColor(3, 105, 161)

                ra = p_k.add_run(hizmet_havuzu[hb])
                ra.font.size = Pt(9.5 + font_fark)
                ra.font.color.rgb = RGBColor(51, 65, 85)

                p_bos = doc.add_paragraph()
                p_bos.paragraph_format.space_before = Pt(0)
                p_bos.paragraph_format.space_after = Pt(4)

            if ozel_not.strip():
                tbl_not = doc.add_table(rows=1, cols=1)
                tbl_not.autofit = False
                tbl_not.columns[0].width = Inches(7.2)
                c_not = tbl_not.cell(0, 0)
                hucre_stili_uygula(c_not, "FEF9C3", sol_cizgi_hex="EAB308")
                p_n = c_not.paragraphs[0]
                p_n.paragraph_format.space_after = Pt(0)
                p_n.paragraph_format.line_spacing = 1.15

                rn1 = p_n.add_run("İşletmenize Özel Teknik Notumuz:\n")
                rn1.bold = True
                rn1.font.size = Pt(10 + font_fark)
                rn1.font.color.rgb = RGBColor(133, 77, 14)

                rn2 = p_n.add_run(ozel_not.strip())
                rn2.font.size = Pt(9.5 + font_fark)
                rn2.font.color.rgb = RGBColor(113, 63, 18)

                p_bos2 = doc.add_paragraph()
                p_bos2.paragraph_format.space_after = Pt(6)

            alt_tbl = doc.add_table(rows=1, cols=1)
            alt_tbl.autofit = False
            alt_tbl.columns[0].width = Inches(7.2)
            c_alt = alt_tbl.cell(0, 0)
            hucre_stili_uygula(c_alt, "F1F5F9", ust_cizgi_hex="0F172A")
            p_alt = c_alt.paragraphs[0]
            p_alt.paragraph_format.space_after = Pt(0)
            p_alt.paragraph_format.line_spacing = 1.15

            ralt1 = p_alt.add_run("7/24 TEKNİK DESTEK & İLETİŞİM  |  Bülent Görgü\n")
            ralt1.bold = True
            ralt1.font.size = Pt(10)
            ralt1.font.color.rgb = RGBColor(15, 23, 42)

            ralt2 = p_alt.add_run("GSM: 0(536) 887 27 25   |   Tel: 0(216) 393 14 04   |   E-Posta: bulent@bulusotomasyon.com\n")
            ralt2.bold = True
            ralt2.font.size = Pt(9.5)
            ralt2.font.color.rgb = RGBColor(2, 132, 199)
          

            import urllib.parse
            from docx.oxml.shared import qn as qn_shared
            import docx.opc.constants

            def word_link_ekle(paragraf, gorunen_metin, hedef_url, renk_hex="0369A1"):
                part = paragraf.part
                r_id = part.relate_to(hedef_url, docx.opc.constants.RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
                hyperlink = OxmlElement('w:hyperlink')
                hyperlink.set(qn_shared('r:id'), r_id)

                yeni_run = OxmlElement('w:r')
                rPr = OxmlElement('w:rPr')

                rFonts = OxmlElement('w:rFonts')
                rFonts.set(qn_shared('w:ascii'), 'Segoe UI')
                rFonts.set(qn_shared('w:hAnsi'), 'Segoe UI')
                rPr.append(rFonts)

                c_el = OxmlElement('w:color')
                c_el.set(qn_shared('w:val'), renk_hex)
                rPr.append(c_el)

                u_el = OxmlElement('w:u')
                u_el.set(qn_shared('w:val'), 'single')
                rPr.append(u_el)

                sz_el = OxmlElement('w:sz')
                sz_el.set(qn_shared('w:val'), '17')
                rPr.append(sz_el)

                yeni_run.append(rPr)
                t_el = OxmlElement('w:t')
                t_el.text = gorunen_metin
                yeni_run.append(t_el)
                hyperlink.append(yeni_run)
                paragraf._p.append(hyperlink)

            harita_url_word = "https://www.google." + "com/maps/search/?api=1&query=" + urllib.parse.quote("Buluş Otomasyon Aydıntepe Mah. Coşkun Sok. No:21 Tuzla İstanbul")
            word_link_ekle(p_alt, "📍 Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL", harita_url_word, renk_hex="475569")

            r_ayrac = p_alt.add_run("   |   ")
            r_ayrac.font.size = Pt(8.5)
            r_ayrac.font.color.rgb = RGBColor(100, 116, 139)

            word_link_ekle(p_alt, "https://bulusotomasyon.com", "https://bulusotomasyon.com", renk_hex="0284C7")


            word_tampon = io.BytesIO()
            doc.save(word_tampon)
            word_tampon.seek(0)
            return word_tampon

        dosya_adi_temiz = re.sub(r"[^a-zA-Z0-9_-]", "_", ascii_normalize(gorunen_firma)).strip("_") or "Musteri"

        with ust_indir_yeri:
            if "PDF" in dosya_formati:
                st.download_button(
                    label="📥 Sunumu İndir",
                    data=kurumsal_pdf_olustur(),
                    file_name=f"Bulus_Otomasyon_Sunum_{dosya_adi_temiz}.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True
                )
            else:
                st.download_button(
                    label="📥 Sunumu İndir",
                    data=kurumsal_word_olustur(),
                    file_name=f"Bulus_Otomasyon_Sunum_{dosya_adi_temiz}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    type="primary",
                    use_container_width=True
                )


# e-posta sablonu

    st.divider()


    import base64
    import streamlit.components.v1 as components

    mail_sol_col, mail_sag_col = st.columns((1.1, 1.3))

    with mail_sol_col:
        st.subheader("1️⃣ E-Posta Konu & Mesaj Düzenleme")
        st.caption("Sol üstten seçtiğiniz firma ve hitap bilgileri otomatik yerleşir. Konuyu ve görsel şablonu ayrı ayrı tek tıkla kopyalayabilirsiniz.")


        varsayilan_konu = f"{gorunen_firma} Üretim Hatları İçin Elektronik Kart, Sürücü & PLC Çözümleri | Buluş Otomasyon"
        if st.session_state.get("son_mail_firma") != gorunen_firma:
            st.session_state["mail_konu_kutu"] = varsayilan_konu
            st.session_state["son_mail_firma"] = gorunen_firma

        duzenlenen_konu = st.text_input("📌 E-Posta Konu Başlığı:", key="mail_konu_kutu")


        components.html(
            f"""
            <button onclick="navigator.clipboard.writeText({duzenlenen_konu!r}); this.innerText='✅ Konu Başlığı Kopyalandı!'; this.style.backgroundColor='#16A34A'; setTimeout(()=>{{this.innerText='📌 Konu Başlığını Tek Tıkla Kopyala'; this.style.backgroundColor='#334155';}}, 2500);" style="
                background-color: #334155;
                color: white;
                border: none;
                padding: 10px 16px;
                font-size: 13.5px;
                font-weight: 600;
                border-radius: 8px;
                cursor: pointer;
                width: 100%;
                font-family: 'Segoe UI', sans-serif;
            ">📌 Konu Başlığını Tek Tıkla Kopyala</button>
            """,
            height=48
        )

        varsayilan_mail_metni = yuklenen.get("mail_metni") if yuklenen.get("mail_metni") else (
            "Buluş Otomasyon olarak; işletmenizin üretim hatlarındaki endüstriyel elektronik kart, AC/DC ve servo motor sürücü, "
            "PLC ve operatör paneli (HMI) sistemlerinin bakım, onarım ve revizyon süreçlerinde profesyonel teknik destek sunuyoruz.\n\n"
            "Üretim duruşlarınızı ve maliyet kayıplarınızı en aza indirmek amacıyla hazırladığımız kurumsal tanıtım ve teknik çözüm "
            "sunumumuzu ekte incelemenize sunar, tanışmak ve yerinde teknik destek sağlamak üzere iletişime geçmenizi temenni ederiz."
        )

        mail_icerik_metni = st.text_area(
            "✍️ E-Posta Mesaj Metniniz (Dilediğiniz gibi düzenleyebilirsiniz):",
            value=varsayilan_mail_metni,
            height=155,
            key="karizmatik_mail_metin"
        )
# buradannn

        # Firmanın genel iletişim ve tüm yetkili kişilerinin özet metnini hazırla
        iletisim_satirlari = [
            f"📞 Firma Tel: {secili_firma_tel}  |  ✉️ Firma E-Posta: {secili_firma_email}"
        ]
        if secili_firma_adres:
            iletisim_satirlari.append(f"📍 Adres: {secili_firma_adres}")
        if secili_firma_yetkilileri:
            iletisim_satirlari.append("👥 Kayıtlı Yetkili Kişiler:")
            for idx_y, yk in enumerate(secili_firma_yetkilileri, 1):
                y_unv = f" ({yk.get('unvan')})" if yk.get("unvan") else ""
                y_t = yk.get("tel") or "-"
                y_m = yk.get("email") or "-"
                iletisim_satirlari.append(f"   {idx_y}. {yk.get('ad', '')}{y_unv} | Tel: {y_t} | E-Posta: {y_m}")
        else:
            iletisim_satirlari.append("👥 Kayıtlı Yetkili Kişiler: Yok")

        otomatik_iletisim_ozeti = "\n".join(iletisim_satirlari)
        aktif_iletisim_kaynak = yuklenen.get("iletisim_ozeti") if yuklenen.get("iletisim_ozeti") is not None else otomatik_iletisim_ozeti
        aktif_crm_not_kaynak = yuklenen.get("crm_notu") if yuklenen.get("crm_notu") is not None else secili_firma_crm_notu

        degisim_imzasi = f"{secilen_etiket}_{bool(yuklenen)}_{yuklenen.get('firma_adi', '') if yuklenen else ''}"
        if st.session_state.get("son_crm_not_etiketi") != degisim_imzasi:
            st.session_state["sunum_iletisim_ozet_kutusu"] = aktif_iletisim_kaynak
            st.session_state["sunum_crm_not_kutusu"] = aktif_crm_not_kaynak
            st.session_state["son_crm_not_etiketi"] = degisim_imzasi

        st.markdown(
            """
            <style>
            textarea[aria-label="📇 Firma İletişim & Tüm Yetkili Kişiler (Bulut Arşive Kaydedilir):"],
            textarea[aria-label="📋 Firmaya Ait Kayıtlı CRM Notu (Sağ alt köşeden aşağı uzatabilirsiniz):"] {
                resize: vertical !important;
                min-height: 85px !important;
            }
            </style>
            """,
            unsafe_allow_html=True
        )
        duzenlenen_iletisim_ozeti = st.text_area(
            "📇 Firma İletişim & Tüm Yetkili Kişiler (Bulut Arşive Kaydedilir):",
            height=115,
            key="sunum_iletisim_ozet_kutusu"
        )
        duzenlenen_crm_notu = st.text_area(
            "📋 Firmaya Ait Kayıtlı CRM Notu (Sağ alt köşeden aşağı uzatabilirsiniz):",
            height=100,
            key="sunum_crm_not_kutusu",
            placeholder="Bu firmaya ait CRM kartında kayıtlı özel not bulunmuyor. Buraya yazıp kaydettiğinizde hem bulut arşive hem de firma kartına kaydedilir..."
        )

        if st.button("💾 Sunumu & E-Postayı Bulut Arşive Kaydet", type="primary", use_container_width=True, key="btn_arsiv_kaydet"):
            import json
            kayit_zamani_str = (datetime.utcnow() + timedelta(hours=3)).strftime("%d.%m.%Y %H:%M")
            arsiv_paketi = {
                "firma_adi": gorunen_firma,
                "yetkili": hedef_yetkili.strip(),
                "yetkili_listesi": secili_firma_yetkilileri,
                "konum": hedef_konum.strip(),
                "giris_metni": giris_metni_duzenle.strip(),
                "hizmetler": secilen_hizmetler,
                "ozel_not": ozel_not.strip(),
                "konu": duzenlenen_konu.strip(),
                "mail_metni": mail_icerik_metni.strip(),
                "iletisim_ozeti": duzenlenen_iletisim_ozeti.strip(),
                "crm_notu": duzenlenen_crm_notu.strip()
            }





            arsiv_satiri = {
                "place_id": f"arsiv_firma_{ascii_normalize(gorunen_firma)}",         
                "firma_adi": gorunen_firma,
                "kategori_basligi": "SunumArsiv",
                "bolge": kayit_zamani_str,
                "il": "Arşiv",
                "ilce": hedef_yetkili.strip() or "Yetkili",
                "alt_klasor": "Arşiv",
                "telefon": "Yok",
                "email": "Yok",
                "adres": duzenlenen_konu.strip()[:120],
                "web_sitesi": "",
                "enlem": None,
                "boylam": None,
                "durum": "SunumArsiv",
                "notlar": json.dumps(arsiv_paketi, ensure_ascii=False)
            }
            supabase.table("firmalar").upsert([arsiv_satiri], on_conflict="place_id").execute()

            # Eğer CRM'den kayıtlı bir firma seçiliyse, o firmanın kendi kartındaki notunu da güncel tut
            if sec_f_obj is not None and duzenlenen_crm_notu.strip() != secili_firma_crm_notu.strip():
                guncel_firma_not_tam = yetkililerle_not_birlestir(secili_firma_yetkilileri, duzenlenen_crm_notu.strip())
                supabase.table("firmalar").update({"notlar": guncel_firma_not_tam}).eq("id", sec_f_obj["id"]).execute()

            st.session_state.pop("yuklenen_arsiv", None)
            st.success(f"✅ '{gorunen_firma}' için sunum, e-posta ve firma notu Supabase bulut arşivine kaydedildi!")
            time.sleep(0.8)
            st.rerun()






    with mail_sag_col:
        # ADIM 1'DE GITHUB'DAN KOPYALADIĞINIZ TAM LİNKİ AŞAĞIDAKİ TIRNAKLARIN İÇİNE YAPIŞTIRIN:
        GITHUB_YUVARLAK_LOGO_URL = "https://github.com/bg05/musteri-bulucu/blob/main/yuvarlak_logo.png?raw=true"

        logo_b64_html = f'<img src="{GITHUB_YUVARLAK_LOGO_URL}" width="56" height="56" style="border-radius: 50%; display: block; border: 0; outline: none;" alt="Buluş Otomasyon" />'

        # Sol taraftaki yazı boyutu kaydırıcısına (font_fark) tam bağlı dinamik boyutlar
        f_mail_firma = 15.5 + font_fark
        f_mail_hitap = 14.0 + font_fark
        f_mail_metin = 13.5 + font_fark
        f_mail_not = 13.0 + font_fark

        mail_paragraflar = "".join(
            [f'<p style="font-size: {f_mail_metin}px; color: #334155; line-height: 1.55; margin: 0 0 10px 0;"><span style="color: #334155;">{satir.strip()}</span></p>' for satir in mail_icerik_metni.split("\n") if satir.strip()]
        )

        mail_not_kutu = f'<div style="background-color: #FEF9C3; border-left: 4px solid #EAB308; padding: 10px 14px; border-radius: 4px; margin: 10px 0; color: #854D0E; font-size: {f_mail_not}px;"><span style="color: #854D0E;"><strong>📌 İşletmenize Özel Teknik Notumuz:</strong><br>{ozel_not.strip()}</span></div>' if ozel_not.strip() else ""
        import urllib.parse
        harita_tam_url = "https://www.google." + "com/maps/search/?api=1&query=" + urllib.parse.quote("Buluş Otomasyon Aydıntepe Mah. Coşkun Sok. No:21 Tuzla İstanbul")

        email_sablon_html = (
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#FEFEFE" style="max-width: 660px; font-family: \'Segoe UI\', Tahoma, Arial, sans-serif; border: 1px solid #CBD5E1; border-radius: 10px; overflow: hidden; background-color: #FEFEFE;">'
            f'<tr><td bgcolor="#0F172A" style="background-color: #0F172A; padding: 16px 12px; border-bottom: 4px solid #00E1FA;">'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td width="12%">&nbsp;</td>'
            f'<td width="62" valign="middle" style="padding: 0; line-height: 0; font-size: 0;">{logo_b64_html}</td>'
            f'<td valign="middle" style="padding: 0 0 2px 14px;">'
            f'<table cellpadding="0" cellspacing="0" border="0">'
            f'<tr><td style="font-size: 20px; font-weight: 800; color: #FEFEFE !important; letter-spacing: 0.5px; white-space: nowrap; line-height: 1.15;"><span style="color: #FEFEFE !important;">BULUŞ OTOMASYON</span></td></tr>'
            f'<tr><td style="font-size: 9.5px; font-weight: 700; color: #00E1FA !important; letter-spacing: 0.4px; padding-top: 4px; line-height: 1.25;"><span style="color: #00E1FA !important;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</span></td></tr>'
            f'</table></td>'
            f'<td width="8%">&nbsp;</td>'
            f'</tr></table></td></tr>'
            f'<tr><td bgcolor="#FEFEFE" style="padding: 20px 24px; color: #1E293B; background-color: #FEFEFE;">'
            f'<div style="font-size: {f_mail_firma}px; font-weight: 800; color: #0F172A;"><span style="color: #0F172A;">{gorunen_firma}{konum_etiket}</span></div>'
            f'<div style="font-size: {f_mail_hitap}px; font-weight: 700; color: #0284C7; margin: 3px 0 12px 0;"><span style="color: #0284C7;">{hitap_metni}</span></div>'
            f'{mail_paragraflar}{mail_not_kutu}</td></tr>'
            f'<tr><td bgcolor="#F0F9FF" align="center" style="background-color: #F0F9FF; padding: 9px 12px; border-top: 1px solid #BAE6FD; border-bottom: 1px solid #BAE6FD; text-align: center;">'
            f'<span style="font-size: 10.5px; font-weight: 700; color: #0369A1 !important; white-space: nowrap;">'
            f'⚡ Marka Bağımsız Garantili Onarım &nbsp;&bull;&nbsp; 🛡️ %99 PLC Program Yedekleme Başarısı &nbsp;&bull;&nbsp; 🚀 Hızlı Test &amp; Teslimat'
            f'</span></td></tr>'
            f'<tr><td bgcolor="#0F172A" style="background-color: #0F172A; padding: 16px 24px; color: #FEFEFE;">'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'<tr><td style="font-size: 14.5px; font-weight: 800; color: #FEFEFE !important; line-height: 1.3;"><span style="color: #FEFEFE !important;">Bülent Görgü</span></td></tr>'
            f'<tr><td style="font-size: 11px; font-weight: 600; color: #00E1FA !important; padding-bottom: 6px; line-height: 1.3;"><span style="color: #00E1FA !important;">7/24 Teknik Destek &amp; Proje Koordinatörü</span></td></tr>'
            f'<tr><td style="font-size: 12px; color: #F1F5F9 !important; line-height: 1.6;"><span style="color: #F1F5F9 !important;">'
            f'<strong>GSM:</strong> 0(536) 887 27 25 &nbsp;|&nbsp; <strong>Tel:</strong> 0(216) 393 14 04<br>'
            f'<strong>E-Posta:</strong> <a href="mailto:bulent@bulusotomasyon.com" style="color: #38BDF8 !important; text-decoration: none;"><span style="color: #38BDF8 !important;">bulent@bulusotomasyon.com</span></a> &nbsp;|&nbsp; '
            f'<strong>Web:</strong> <a href="https://bulusotomasyon.com" target="_blank" rel="noopener noreferrer" style="color: #38BDF8 !important; text-decoration: none;"><span style="color: #38BDF8 !important;">bulusotomasyon.com</span></a>'         
            f'</span></td></tr>'
            f'<tr><td style="font-size: 10.5px; color: #CBD5E1 !important; padding-top: 8px;">'   
            f'<a href="{harita_tam_url}" target="_blank" style="color: #CBD5E1 !important; text-decoration: none;"><span style="color: #CBD5E1 !important;">📍 Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL</span></a>'        
            f'</td></tr>'
            f'</table></td></tr></table>'
        )

        sabit_ust_ve_onizleme = f"""
        <div style="font-family: 'Segoe UI', sans-serif; margin: 0; padding: 0;">
            <div style="
                position: sticky;
                top: 0;
                z-index: 999;
                background-color: #0E1117;
                padding: 4px 0 10px 0;
                display: flex;
                justify-content: space-between;
                align-items: center;
                gap: 10px;
            ">
                <span style="font-size: 19px; font-weight: 700; color: #FAFAFA; white-space: nowrap;">2️⃣ E-Posta Önizleme</span>
                <button onclick="kopyalaSablon()" id="btnKopyala" style="
                    background: linear-gradient(90deg, #0284C7 0%, #0369A1 100%);
                    color: white;
                    border: none;
                    padding: 8px 14px;
                    font-size: 13px;
                    font-weight: 700;
                    border-radius: 7px;
                    cursor: pointer;
                    white-space: nowrap;
                    box-shadow: 0 3px 8px rgba(2, 132, 199, 0.35);
                ">📋 Şablonu Kopyala</button>
            </div>
            <div id="sablonAlani">{email_sablon_html}</div>
            <script>
            function kopyalaSablon() {{
                const alan = document.getElementById('sablonAlani');
                const range = document.createRange();
                range.selectNode(alan);
                window.getSelection().removeAllRanges();
                window.getSelection().addRange(range);
                document.execCommand('copy');
                window.getSelection().removeAllRanges();
                const btn = document.getElementById('btnKopyala');
                btn.innerText = '✅ Kopyalandı! (Ctrl+V)';
                btn.style.background = '#16A34A';
                setTimeout(() => {{
                    btn.innerText = '📋 Şablonu Kopyala';
                    btn.style.background = 'linear-gradient(90deg, #0284C7 0%, #0369A1 100%)';
                }}, 3000);
            }}
            </script>
        </div>
        """
        components.html(sabit_ust_ve_onizleme, height=490, scrolling=True)

# BU ASAGIDAKI KOD BAKIM ONARIM TEKLIFI MODULU
if st.session_state["aktif_ekran"] == "teklif":
    import io
    import os
    import json
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib import colors

    st.markdown("<h1 style='text-align: center; font-size: 32px; color: #FFFFFF; background: linear-gradient(90deg, #0F172A 0%, #1E293B 50%, #0F172A 100%); border-top: 2px solid #10B981; border-bottom: 2px solid #10B981; padding: 14px; border-radius: 10px;'>💰 Kurumsal Bakım, Onarım & Malzeme Fiyat Teklifi Stüdyosu</h1>", unsafe_allow_html=True)



    # 1. Supabase Bulut Arşivi (Önbelleksiz Anlık Sorgu)
    res_tk_arsiv = supabase.table("firmalar").select("*").eq("durum", "TeklifArsiv").order("olusturulma_tarihi", desc=True).execute()
    teklif_arsivleri = res_tk_arsiv.data or []
    with st.expander(f"🗄️ Kayıtlı Fiyat Teklifleri Bulut Arşivi ({len(teklif_arsivleri)} Teklif)", expanded=True):
        if not teklif_arsivleri:
            st.info("Henüz bulut arşive kaydedilmiş bir teklif bulunmuyor.")
        else:
            t_arsiv_secenekler = []
            for a in teklif_arsivleri:
                ilk_urun = ""
                onay_rozet = "⏳ Bekliyor"
                try:
                    p_oku = json.loads(a.get("notlar") or "{}")
                    if p_oku.get("dijital_onay_durumu") == "ONAYLANDI":
                        onay_rozet = f"✅ ONAYLANDI ({p_oku.get('dijital_onay_tarihi', '')})"
                    klm_l = p_oku.get("kalemler") or []
                    if klm_l:
                        ilk_urun = f" | 📦 {klm_l[0].get('Hizmet / Malzeme Açıklaması', '')[:28]}..."
                except Exception:
                    pass
                t_arsiv_secenekler.append(f"{onay_rozet} | 🕒 {a.get('bolge', '')} | {a.get('firma_adi', '')} — {a.get('adres', '')}{ilk_urun}")




            sec_t_arsiv_lbl = st.selectbox("📂 Geri Yüklenecek Kayıtlı Teklifi Seçin:", t_arsiv_secenekler, key="teklif_arsiv_sec_box")
            sec_t_arsiv_obj = teklif_arsivleri[t_arsiv_secenekler.index(sec_t_arsiv_lbl)]

            try:
                sec_paket_kontrol = json.loads(sec_t_arsiv_obj.get("notlar") or "{}")
                if sec_paket_kontrol.get("dijital_onay_durumu") == "ONAYLANDI":
                    st.success(f"🎉 **Müşteri Dijital Onayı Alındı!** Onaylayan: **{sec_paket_kontrol.get('dijital_onaylayan', '-')}** | Tarih: **{sec_paket_kontrol.get('dijital_onay_tarihi', '-')}**")

                    if sec_paket_kontrol.get("dijital_imza_b64"):
                        st.markdown(
                            f'<div style="margin: 8px 0;">'
                            f'<div style="background: #FFFFFF; border: 2px solid #16A34A; border-radius: 10px; padding: 24px; min-height: 220px; display: flex; align-items: center; justify-content: center; max-width: 480px;">'
                            f'<img src="{sec_paket_kontrol["dijital_imza_b64"]}" style="width: 100%; max-height: 210px; object-fit: contain; display: block;" />'
                            f'</div>'
                            f'<div style="color: #94A3B8; font-size: 12.5px; font-weight: 700; margin-top: 6px;">✍️ Müşterinin Attığı Dijital İmza</div>'
                            f'</div>',
                            unsafe_allow_html=True
                        )




            except Exception:
                pass

            ta_c1, ta_c2 = st.columns((3, 1))





            if ta_c1.button("🔄 Seçili Teklifi Ekrana Geri Yükle", type="primary", use_container_width=True, key="btn_teklif_arsiv_yukle"):
                try:
                    t_paket = json.loads(sec_t_arsiv_obj.get("notlar") or "{}")
                    st.session_state["yuklenen_teklif_arsiv"] = t_paket
                    for k_s in list(st.session_state.keys()):
                        if k_s.startswith("tk_"):
                            st.session_state.pop(k_s, None)
                    st.success("✅ Kayıtlı teklif tüm kalemleriyle geri yüklendi!")
                    time.sleep(0.5)
                    st.rerun()
                except Exception:
                    st.error("Teklif verisi okunamadı.")

            if ta_c2.button("🗑️ Teklifi Sil", use_container_width=True, key="btn_teklif_arsiv_sil"):
                supabase.table("firmalar").delete().eq("id", sec_t_arsiv_obj["id"]).execute()
                st.rerun()

    # 2. Akıllı Firma Arama & Klasör Filtresi
    tum_teklif_firmalari = [
        k for k in tum_kayitlar
        if k.get("durum") not in ("SabitKonum", "AlarmAjanda", "SunumArsiv", "TeklifArsiv") and k.get("firma_adi")
    ]


    t_firma_secenekler = ["✍️ Elle Yeni Müşteri Bilgisi Gir"] + [
        f"{f.get('firma_adi')} ({f.get('il', '')}/{f.get('ilce', '')})" for f in tum_teklif_firmalari
    ]

    def _teklif_kutularini_sifirla():
        st.session_state.pop("yuklenen_teklif_arsiv", None)
        for k_s in list(st.session_state.keys()):
            if k_s.startswith("tk_"):
                st.session_state.pop(k_s, None)

    t_sol_col, t_sag_col = st.columns((1.45, 1.15)) # tablo geniş dursun.

    with t_sol_col:
        kalici_teklif_havuz_set = kalici_havuz_oku("sabit_havuz_teklif")
        tum_crm_firmalar_tk = [
            k for k in tum_kayitlar
            if k.get("durum") not in ("SabitKonum", "AlarmAjanda", "SunumArsiv", "TeklifArsiv") and k.get("firma_adi")
        ]
        secilen_teklif_havuzu = [
            f for f in tum_crm_firmalar_tk
            if f.get("id") in kalici_teklif_havuz_set
        ]
        if secilen_teklif_havuzu:
            with st.container(border=True):
                th_ust1, th_ust2 = st.columns((3.2, 1.3))
                th_ust1.markdown(f"**💰 Teklife Seçilen Firmalar ({len(secilen_teklif_havuzu)} Adet) — Tıklayıp Yükleyin:**")
                if th_ust2.button("🗑️ Listeyi Temizle", key="btn_teklif_havuz_sifirla", use_container_width=True):
                    kalici_havuz_kaydet("sabit_havuz_teklif", set())
                    for k_anahtar in list(st.session_state.keys()):
                        if k_anahtar.startswith("ana_teklif_chk_"):
                            st.session_state.pop(k_anahtar, None)
                    st.rerun()

                for tf_item in secilen_teklif_havuzu:
                    tf_etiket = f"{tf_item.get('firma_adi')} ({tf_item.get('il', '')}/{tf_item.get('ilce', '')})"
                    tb_c1, tb_c2 = st.columns((4.5, 0.8))
                    if tb_c1.button(f"🏢 {tf_etiket}", key=f"btn_tk_secili_yukle_{tf_item['id']}", use_container_width=True):
                        if tf_etiket in t_firma_secenekler:
                            st.session_state["teklif_ana_firma_box"] = tf_etiket
                        st.session_state.pop("yuklenen_teklif_arsiv", None)
                        st.rerun()
                    if tb_c2.button("✖️", key=f"btn_tk_secili_cikar_{tf_item['id']}", help="Bu firmayı teklif listesinden çıkar ve tikini kaldır", use_container_width=True):
                        kalici_teklif_havuz_set.discard(tf_item["id"])
                        kalici_havuz_kaydet("sabit_havuz_teklif", kalici_teklif_havuz_set)
                        st.session_state.pop(f"ana_teklif_chk_{tf_item['id']}", None)
                        st.rerun()

        st.subheader("1️⃣ Müşteri & Teklif Üst Bilgileri")
        sec_t_etiket = st.selectbox(



            "🏢 Müşteri Seçin veya Elle Girin:",
            t_firma_secenekler,
            key="teklif_ana_firma_box",
            on_change=_teklif_kutularini_sifirla
        )

        yuklenen_tk = st.session_state.get("yuklenen_teklif_arsiv", {})
        tk_var_ad = ""
        tk_var_adres = ""
        tk_var_tel = ""
        tk_var_mail = ""
        tk_yetkililer = []
        tk_crm_not = ""
        sec_tk_obj = None

        if sec_t_etiket != "✍️ Elle Yeni Müşteri Bilgisi Gir" and sec_t_etiket in t_firma_secenekler:
            idx_tf = t_firma_secenekler.index(sec_t_etiket) - 1
            sec_tk_obj = tum_teklif_firmalari[idx_tf]
            tk_var_ad = sec_tk_obj.get("firma_adi", "")
            tk_var_adres = sec_tk_obj.get("adres", "") or f"{sec_tk_obj.get('ilce', '')} / {sec_tk_obj.get('il', '')}".strip(" /")
            tk_var_tel = sec_tk_obj.get("telefon", "") if sec_tk_obj.get("telefon") != "Yok" else ""
            tk_var_mail = sec_tk_obj.get("email", "") if sec_tk_obj.get("email") != "Yok" else ""
            tk_yetkililer, tk_crm_not = nottan_yetkilileri_ayir(sec_tk_obj.get("notlar"))

        if yuklenen_tk:
            tk_var_ad = yuklenen_tk.get("firma_adi", tk_var_ad)
            tk_var_adres = yuklenen_tk.get("adres", tk_var_adres)
            tk_var_tel = yuklenen_tk.get("tel", tk_var_tel)
            tk_var_mail = yuklenen_tk.get("email", tk_var_mail)
            if yuklenen_tk.get("yetkili_listesi"):
                tk_yetkililer = yuklenen_tk.get("yetkili_listesi")
            if yuklenen_tk.get("crm_notu") is not None:
                tk_crm_not = yuklenen_tk.get("crm_notu")

        tk_benzersiz = ascii_normalize(tk_var_ad or sec_t_etiket)[:22] or "yeni"
        tk_sec_yetkili_ad = ""
        tk_y_sec = "yok"
        if tk_yetkililer:
            tk_y_liste = [
                f"{y.get('ad', '')} ({y.get('unvan')})" if y.get("unvan") else y.get("ad", "")
                for y in tk_yetkililer
            ] + ["✍️ Farklı Bir Yetkili Yaz"]
            tk_y_sec = st.selectbox("👤 Kayıtlı Yetkili Kişi Seçin:", tk_y_liste, key=f"tk_yetkili_sel_{tk_benzersiz}")
            if tk_y_sec != "✍️ Farklı Bir Yetkili Yaz":
                tk_y_obj = tk_yetkililer[tk_y_liste.index(tk_y_sec)]
                tk_sec_yetkili_ad = tk_y_obj.get("ad", "")
                if tk_y_obj.get("tel"):
                    tk_var_tel = tk_y_obj.get("tel")
                if tk_y_obj.get("email"):
                    tk_var_mail = tk_y_obj.get("email")

        if yuklenen_tk and yuklenen_tk.get("yetkili"):
            tk_var_yetkili = yuklenen_tk.get("yetkili")
        elif tk_y_sec == "✍️ Farklı Bir Yetkili Yaz":
            tk_var_yetkili = ""
        else:
            tk_var_yetkili = tk_sec_yetkili_ad if tk_sec_yetkili_ad else "Bakım / Satınalma Birimi"

        tk_firma_adi = st.text_input("🏭 Müşteri Firma Unvanı:", value=tk_var_ad, placeholder="Örn: ABC Makina Sanayi A.Ş.", key=f"tk_inp_ad_{tk_benzersiz}")
        tk_yetkili = st.text_input("👤 İlgili Yetkili / Birim:", value=tk_var_yetkili, key=f"tk_inp_yetkili_{tk_benzersiz}_{ascii_normalize(tk_y_sec)[:15]}")

        tk_adres = st.text_input("📍 Firma Adresi:", value=tk_var_adres, placeholder="Örn: Tuzla / İstanbul", key=f"tk_inp_adr_{tk_benzersiz}")

        tc1, tc2 = st.columns(2)
        tk_tel = tc1.text_input("📞 Telefon:", value=tk_var_tel, key=f"tk_inp_tel_{tk_benzersiz}")
        tk_email = tc2.text_input("✉️ E-Posta:", value=tk_var_mail, key=f"tk_inp_mail_{tk_benzersiz}")

        tu1, tu2, tu3 = st.columns((1.2, 1.1, 1.0))
        varsayilan_teklif_no = yuklenen_tk.get("teklif_no") if yuklenen_tk else f"BO-{simdi_tr.strftime('%Y%m%d-%H%M')}"
        tk_no = tu1.text_input("🔢 Teklif No:", value=varsayilan_teklif_no, key=f"tk_inp_no_{tk_benzersiz}")
        tk_tarih = tu2.text_input("📅 Tarih:", value=yuklenen_tk.get("tarih", simdi_tr.strftime("%d.%m.%Y")) if yuklenen_tk else simdi_tr.strftime("%d.%m.%Y"), key=f"tk_inp_tar_{tk_benzersiz}")
        para_secenekleri = ["₺ TL", "$ USD", "€ EUR"]
        para_idx = para_secenekleri.index(yuklenen_tk.get("para_birimi")) if (yuklenen_tk and yuklenen_tk.get("para_birimi") in para_secenekleri) else 0
        tk_para = tu3.selectbox("💱 Para Birimi:", para_secenekleri, index=para_idx, key=f"tk_inp_para_{tk_benzersiz}")

        varsayilan_tk_sunus = yuklenen_tk.get("sunus_metni") if (yuklenen_tk and yuklenen_tk.get("sunus_metni") is not None) else (
            "Firmamıza göndermiş olduğunuz aşağıdaki cihazların bakım ve onarım işlemlerine ait ayrıntılı "
            "fiyatlandırma tablosunu bilginize sunuyoruz. Cihazların bakım ve onarım işlemini onaylıyorsanız "
            "lütfen imzalayarak aşağıdaki e-posta adresimize göndermenizi rica ederiz."
        )
        tk_sunus_metni = st.text_area("✉️ Teklif Bilgilendirme / Sunuş Metni (Belgede Görünür):", value=varsayilan_tk_sunus, height=90, key=f"tk_inp_sunus_{tk_benzersiz}")

        tk_veren_kisi = "Bülent Görgü - Proje Koordinatörü"
        varsayilan_onay_unvan = ""
        if tk_yetkililer and tk_y_sec != "✍️ Farklı Bir Yetkili Yaz" and tk_y_sec in [f"{y.get('ad', '')} ({y.get('unvan')})" if y.get("unvan") else y.get("ad", "") for y in tk_yetkililer]:
            sec_y_o = next((y for y in tk_yetkililer if y.get("ad") == tk_sec_yetkili_ad), {})
            if sec_y_o.get("unvan"):
                varsayilan_onay_unvan = f"{tk_sec_yetkili_ad} - {sec_y_o.get('unvan')}"
        tk_onaylayan_kisi = st.text_input(
            "🖊️ Onaylayan Müşteri (Ad / Ünvan):",
            value=yuklenen_tk.get("onaylayan_kisi", varsayilan_onay_unvan) if yuklenen_tk else varsayilan_onay_unvan,
            placeholder="Örn: Cihat Güner - Bakım Müdürü",
            key=f"tk_inp_onaylayan_{tk_benzersiz}_{ascii_normalize(tk_y_sec)[:15]}"
        )

    

        st.divider()
        st.subheader("2️⃣ KDV, İskonto & Ticari Şartlar")
        
        hesap_c1, hesap_c2 = st.columns(2)
        varsayilan_kdv = int(yuklenen_tk.get("kdv_orani", 20)) if yuklenen_tk else 20
        tk_kdv_oran = hesap_c1.number_input("📊 KDV Oranı (%):", min_value=0, max_value=100, value=varsayilan_kdv, step=1, key=f"tk_kdv_{tk_benzersiz}")

        tk_iskonto = hesap_c2.number_input(f"🏷️ İskonto Tutarı ({tk_para}):", min_value=0.0, value=float(yuklenen_tk.get("iskonto", 0.0)) if yuklenen_tk else 0.0, step=50.0, key=f"tk_isk_{tk_benzersiz}")

        varsayilan_sartlar = yuklenen_tk.get("ticari_sartlar") if yuklenen_tk else (
            "• Teklif Geçerlilik Süresi: Teklif tarihinden itibaren 15 (on beş) iş günüdür.\n"
            "• Teslimat Süresi: Sipariş onayına müteakip 3 - 5 iş günü içerisinde test edilerek teslim edilir.\n"
            "• Garanti Koşulları: Yapılan onarım işçiliği ve değişen elektronik komponentler 6 (altı) ay Buluş Otomasyon garantisi altındadır.\n"
            "• Ödeme Şekli: Teslimatta / Fatura kesiminde havale/EFT."
        )
        tk_sartlar = st.text_area("📜 Ticari Şartlar & Garanti Bilgisi (Belgede Görünür):", value=varsayilan_sartlar, height=115, key=f"tk_sart_{tk_benzersiz}")

        varsayilan_tk_crm_not = yuklenen_tk.get("crm_notu") if (yuklenen_tk and yuklenen_tk.get("crm_notu") is not None) else tk_crm_not
        tk_ozel_crm_not = st.text_area(
            "📋 Firmaya Ait Kayıtlı Özel CRM Notu (Belgede görünmez, bulut arşive kaydedilir):",
            value=varsayilan_tk_crm_not,
            height=85,
            key=f"tk_crm_not_box_{tk_benzersiz}"
        )
        tk_kayit_buton_alani = st.empty()

    st.divider()
    _, orta_tablo_col, _ = st.columns((0.35, 5.3, 0.35))
    with orta_tablo_col:
        st.subheader("3️⃣ Teklif Kalemleri & Fiyatlandırma Tablosu")
        st.caption("Tabloya tıklayarak yeni satır ekleyebilir, açıklama, miktar ve birim fiyatları geniş alanda rahatça düzenleyebilirsiniz:")

        varsayilan_kalemler = yuklenen_tk.get("kalemler") if (yuklenen_tk and yuklenen_tk.get("kalemler")) else [
            {"Hizmet / Malzeme Açıklaması": "Endüstriyel Elektronik Bakım, Onarımı ve Test", "Miktar": 1, "Birim": "Adet", "Birim Fiyat": 0.0}
        ]

        kalemler_df = pd.DataFrame(varsayilan_kalemler)
        duzenlenen_kalemler_df = st.data_editor(
            kalemler_df,
            num_rows="dynamic",
            height=160,
            use_container_width=True,
            key=f"tk_kalem_editor_{tk_benzersiz}_{bool(yuklenen_tk)}",
            column_config={
                "Hizmet / Malzeme Açıklaması": st.column_config.TextColumn("Hizmet / Malzeme Açıklaması", width="large", required=True),
                "Miktar": st.column_config.NumberColumn("Miktar", min_value=0.0, step=1.0, format="%.2f"),
                "Birim": st.column_config.SelectboxColumn("Birim", options=["Adet", "Set", "Saat", "Gün", "Hizmet", "Metre"], default="Adet"),
                "Birim Fiyat": st.column_config.NumberColumn(f"Birim Fiyat ({tk_para})", min_value=0.0, step=50.0, format="%.2f")
            }
        )



    gecerli_kalemler = []
    ara_toplam = 0.0
    for _, r_kalem in duzenlenen_kalemler_df.iterrows():
        aciklama_k = str(r_kalem.get("Hizmet / Malzeme Açıklaması") or "").strip()
        if not aciklama_k:
            continue
        miktar_k = float(r_kalem.get("Miktar") or 0.0)
        birim_k = str(r_kalem.get("Birim") or "Adet").strip()
        birim_fiyat_k = float(r_kalem.get("Birim Fiyat") or 0.0)
        satir_tutar = round(miktar_k * birim_fiyat_k, 2)
        ara_toplam += satir_tutar
        gecerli_kalemler.append({
            "Hizmet / Malzeme Açıklaması": aciklama_k,
            "Miktar": miktar_k,
            "Birim": birim_k,
            "Birim Fiyat": birim_fiyat_k,
            "Tutar": satir_tutar
        })

    iskontolu_toplam = max(0.0, round(ara_toplam - tk_iskonto, 2))
    kdv_tutari = round(iskontolu_toplam * (tk_kdv_oran / 100.0), 2)
    genel_toplam = round(iskontolu_toplam + kdv_tutari, 2)

    with tk_kayit_buton_alani:
        if st.button("💾 Teklifi & Müşteri Notunu Bulut Arşive Kaydet", type="primary", use_container_width=True, key="btn_teklif_arsiv_kaydet"):
            gorunen_tk_firma = re.sub(r"\s*\[AI\]\s*", "", tk_firma_adi, flags=re.IGNORECASE).strip() or "Musteri"
           
            simdi_kayit_obj = datetime.utcnow() + timedelta(hours=3)
            kayit_z_tk = simdi_kayit_obj.strftime("%d.%m.%Y %H:%M:%S")
            benzersiz_zaman_kodu = simdi_kayit_obj.strftime("%Y%m%d_%H%M%S")


            teklif_paketi = {
                "firma_adi": gorunen_tk_firma,
                "yetkili": tk_yetkili.strip(),
                "yetkili_listesi": tk_yetkililer,
                "adres": tk_adres.strip(),
                "tel": tk_tel.strip(),
                "email": tk_email.strip(),
                "teklif_no": tk_no.strip(),
                "tarih": tk_tarih.strip(),
                "para_birimi": tk_para,
                "sunus_metni": tk_sunus_metni.strip(),
                "veren_kisi": tk_veren_kisi.strip(),
                "onaylayan_kisi": tk_onaylayan_kisi.strip(),
                "kalemler": gecerli_kalemler,
                "kdv_orani": tk_kdv_oran,
                "iskonto": tk_iskonto,
                "ticari_sartlar": tk_sartlar.strip(),
                "crm_notu": tk_ozel_crm_not.strip()
            }
            teklif_db_satir = {
                "place_id": f"BO{benzersiz_zaman_kodu.replace('_', '')}",
                "firma_adi": gorunen_tk_firma,
                "kategori_basligi": "TeklifArsiv",
                "bolge": kayit_z_tk,
                "il": "TeklifArşiv",
                "ilce": tk_no.strip() or "Teklif",
                "alt_klasor": "TeklifArşiv",
                "telefon": tk_tel.strip() or "Yok",
                "email": tk_email.strip() or "Yok",
                "adres": f"No: {tk_no.strip()} | Toplam: {genel_toplam:,.2f} {tk_para}",
                "web_sitesi": "",
                "enlem": None,
                "boylam": None,
                "durum": "TeklifArsiv",
                "notlar": json.dumps(teklif_paketi, ensure_ascii=False)
            }



            supabase.table("firmalar").upsert([teklif_db_satir], on_conflict="place_id").execute()
            if sec_tk_obj is not None and tk_ozel_crm_not.strip() != tk_crm_not.strip():
                yeni_f_not = yetkililerle_not_birlestir(tk_yetkililer, tk_ozel_crm_not.strip())
                supabase.table("firmalar").update({"notlar": yeni_f_not}).eq("id", sec_tk_obj["id"]).execute()

            st.session_state.pop("yuklenen_teklif_arsiv", None)
            st.session_state["son_kaydedilen_onay_kodu"] = teklif_db_satir["place_id"]
            st.success(f"✅ '{gorunen_tk_firma}' için {tk_no.strip()} numaralı teklif bulut arşive kaydedildi!")
            time.sleep(0.8)
            st.rerun()



    bekleyen_teklif_listesi = []
    for a_item in teklif_arsivleri:
        try:
            p_bkl = json.loads(a_item.get("notlar") or "{}")
            if p_bkl.get("dijital_onay_durumu") != "ONAYLANDI":
                bekleyen_teklif_listesi.append((a_item, p_bkl))
        except Exception:
            pass

    if bekleyen_teklif_listesi:
        import urllib.parse as _up_paylas
        with st.expander(f"⏳ Onay Bekleyen Teklifler & Paylaşım Linkleri ({len(bekleyen_teklif_listesi)} Bekleyen)", expanded=False):
            bkl_etiketler = [
                f"⏳ {b_satir.get('firma_adi', '')} | {b_satir.get('adres', '')} | 🕒 {b_satir.get('bolge', '')}"
                for b_satir, _ in bekleyen_teklif_listesi
            ]
            varsayilan_bkl_idx = 0
            son_kod = st.session_state.get("son_kaydedilen_onay_kodu")
            if son_kod:
                for i_bkl, (b_s, _) in enumerate(bekleyen_teklif_listesi):
                    if b_s.get("place_id") == son_kod:
                        varsayilan_bkl_idx = i_bkl
                        break

            sec_bkl_lbl = st.selectbox(
                "📋 Onay Linki Paylaşılacak Teklifi Seçin:",
                bkl_etiketler,
                index=varsayilan_bkl_idx,
                key="bekleyen_teklif_sec_box"
            )
            sec_bkl_satir, sec_bkl_paket = bekleyen_teklif_listesi[bkl_etiketler.index(sec_bkl_lbl)]


            onay_kod_goster = sec_bkl_satir.get("place_id", "")
            uygulama_ana_url = "https://musteri-bulucu-bvvhwdr6tpvtdbz6ujkgru." + "streamlit.app"
            tam_musteri_onay_linki = f"{uygulama_ana_url}/?onay={onay_kod_goster}"

            bkl_kalemler_ozet = ", ".join([
                f"{k.get('Hizmet / Malzeme Açıklaması', '')} ({k.get('Miktar', 1):g} {k.get('Birim', 'Adet')})"
                for k in (sec_bkl_paket.get("kalemler") or [])
            ])
            st.caption(f"👤 Yetkili: **{sec_bkl_paket.get('yetkili') or '-'}** | 📦 İçerik: {bkl_kalemler_ozet or 'Belirtilmedi'}")
            st.code(tam_musteri_onay_linki, language=None)

            paylas_firma_ad = sec_bkl_paket.get("firma_adi") or "Sayın Yetkili"
            paylas_yetkili_ad = sec_bkl_paket.get("yetkili") or "Yetkili"
            paylas_tk_no = sec_bkl_paket.get("teklif_no") or ""
            paylas_metin = (
                f"Sayın {paylas_yetkili_ad},\n\n"
                f"Buluş Otomasyon olarak {paylas_firma_ad} için hazırladığımız {paylas_tk_no} numaralı fiyat teklifimizi "
                f"aşağıdaki dijital onay bağlantısından inceleyip tek tıkla imzalayarak onaylayabilirsiniz:\n\n"
                f"{tam_musteri_onay_linki}\n\n"
                f"İyi çalışmalar dileriz.\nBülent Görgü | Buluş Otomasyon"
            )
            wp_paylas_url = "https://wa." + "me/?text=" + _up_paylas.quote(paylas_metin)
            mail_konu_paylas = _up_paylas.quote(f"Buluş Otomasyon Fiyat Teklifi ({paylas_tk_no}) - {paylas_firma_ad}")
            mail_govde_paylas = _up_paylas.quote(paylas_metin)
            hedef_mail_alici = sec_bkl_paket.get("email", "").strip()
            if hedef_mail_alici in ("", "Yok", "Taranmadı", "Web Sitesi Yok"):
                hedef_mail_alici = ""
            mailto_url = f"mailto:{hedef_mail_alici}?subject={mail_konu_paylas}&body={mail_govde_paylas}"






            p_b1, p_b2, p_b3 = st.columns(3)
            with p_b1:
                components.html(
                    f"""
                    <button onclick="navigator.clipboard.writeText({tam_musteri_onay_linki!r}); this.innerText='✅ Link Kopyalandı!'; this.style.background='#16A34A'; setTimeout(()=>{{this.innerText='📋 Linki Tek Tıkla Kopyala'; this.style.background='#0284C7';}}, 2500);" style="
                        background: #0284C7; color: white; border: none; padding: 9px 12px;
                        font-size: 13px; font-weight: 700; border-radius: 7px; cursor: pointer;
                        width: 100%; font-family: 'Segoe UI', sans-serif;
                    ">📋 Linki Tek Tıkla Kopyala</button>
                    """,
                    height=44
                )
            with p_b2:
                st.link_button("💬 WhatsApp ile Gönder", wp_paylas_url, use_container_width=True)
            with p_b3:
                st.link_button("✉️ E-Posta ile Gönder", mailto_url, use_container_width=True)


    


    with t_sag_col:
        st.subheader("4️⃣ Teklif Önizleme & Belge İndirme")
        tk_ust_c1, tk_ust_c2 = st.columns((2.1, 1.2))
        with tk_ust_c1:
            tk_belge_format = st.radio(
                "📄 Belge Formatı Seçin:",
                ["📕 PDF Teklif Formu (.pdf)", "📘 Word Teklif Formu (.docx)"],
                horizontal=True,
                key="tk_format_radio"
            )
        with tk_ust_c2:
            st.write("")
            tk_indir_alani = st.empty()

        tk_gorunen_firma = re.sub(r"\s*\[AI\]\s*", "", tk_firma_adi, flags=re.IGNORECASE).strip() if tk_firma_adi.strip() else "Sayın Müşterimiz"
        tk_yetkili_temiz = tk_yetkili.strip()
        if not tk_yetkili_temiz:
            tk_hitap_str = "Sayın Yetkili"
        elif tk_yetkili_temiz.lower().startswith("sayın "):
            tk_hitap_str = tk_yetkili_temiz
        else:
            tk_hitap_str = f"Sayın {tk_yetkili_temiz}"

        para_sembol = tk_para.split()[0] if tk_para else "₺"
        def para_fmt(sayi):
            return f"{sayi:,.2f} {para_sembol}".replace(",", "X").replace(".", ",").replace("X", ".")


        import base64 as _b64_tk
        tk_logo_html = ""
        if os.path.exists("logo.png"):
            with open("logo.png", "rb") as _lf:
                _logo_b64_str = _b64_tk.b64encode(_lf.read()).decode("utf-8")
            tk_logo_html = f'<img src="data:image/png;base64,{_logo_b64_str}" width="54" height="54" style="border-radius: 50%; background: #FFFFFF; padding: 3px; border: 2px solid #00E5FF; box-shadow: 0 0 10px rgba(0,229,255,0.6); flex-shrink: 0; display: block;" />'

        aktif_format_rozet = "📕 PDF ÖNİZLEME (A4)" if "PDF" in tk_belge_format else "📘 WORD (.DOCX) ÖNİZLEME"
        oz_c1, oz_c2 = st.columns((2.2, 1.5))
        oz_c1.caption(f"👁️ Aktif Görünüm: **{aktif_format_rozet}**")
        yazdirma_modu_aktif = oz_c2.checkbox("🖨️ Yazdırma Modu (Dijital Butonu Gizle)", value=False, key="tk_yazdirma_modu_chk")



        import urllib.parse
        tk_harita_url = "https://www.google." + "com/maps/search/?api=1&query=" + urllib.parse.quote("Buluş Otomasyon Aydıntepe Mah. Coşkun Sok. No:21 Tuzla İstanbul")







        iskonto_satir_html = f'<tr><td style="padding: 4px 10px; color: #DC2626;">İskonto:</td><td style="padding: 4px 10px; text-align: right; color: #DC2626; font-weight: 600;">-{para_fmt(tk_iskonto)}</td></tr>' if tk_iskonto > 0 else ""
        sartlar_html = "<br>".join([s.strip() for s in tk_sartlar.split("\n") if s.strip()])



        tk_email_temiz = "" if tk_email.strip() in ("", "Yok", "Taranmadı", "Web Sitesi Yok", "Bulunamadı", "Erişilemedi") else tk_email.strip()
        sunus_html = "<br>".join([s.strip() for s in tk_sunus_metni.split("\n") if s.strip()])

        aktif_onay_kodu_tk = ""
        if yuklenen_tk:
            for a_k in teklif_arsivleri:
                try:
                    p_tmp = json.loads(a_k.get("notlar") or "{}")
                    if p_tmp.get("teklif_no") == yuklenen_tk.get("teklif_no") and p_tmp.get("firma_adi") == yuklenen_tk.get("firma_adi"):
                        aktif_onay_kodu_tk = a_k.get("place_id", "")
                        break
                except Exception:
                    pass

        if not aktif_onay_kodu_tk:
            aktif_onay_kodu_tk = st.session_state.get("son_kaydedilen_onay_kodu", "")

        teklif_degisti_mi = False
        if yuklenen_tk and yuklenen_tk.get("dijital_onay_durumu") == "ONAYLANDI":
            eski_kalem_ozet = [(k.get("Hizmet / Malzeme Açıklaması", "").strip(), float(k.get("Miktar", 0)), float(k.get("Birim Fiyat", 0))) for k in (yuklenen_tk.get("kalemler") or [])]
            yeni_kalem_ozet = [(k.get("Hizmet / Malzeme Açıklaması", "").strip(), float(k.get("Miktar", 0)), float(k.get("Birim Fiyat", 0))) for k in gecerli_kalemler]
            if (
                eski_kalem_ozet != yeni_kalem_ozet
                or float(yuklenen_tk.get("iskonto", 0)) != float(tk_iskonto)
                or int(yuklenen_tk.get("kdv_orani", 20)) != int(tk_kdv_oran)
            ):
                teklif_degisti_mi = True

        aktif_onay_url_tk = ("https://musteri-bulucu-bvvhwdr6tpvtdbz6ujkgru." + "streamlit.app/?onay=" + aktif_onay_kodu_tk) if (aktif_onay_kodu_tk and not yazdirma_modu_aktif and not teklif_degisti_mi) else ""
        kayitli_imza_b64 = "" if teklif_degisti_mi else (yuklenen_tk.get("dijital_imza_b64", "") if yuklenen_tk else "")
        onay_durumu_tk = "" if teklif_degisti_mi else (yuklenen_tk.get("dijital_onay_durumu", "") if yuklenen_tk else "")
        onay_tarihi_tk = "" if teklif_degisti_mi else (yuklenen_tk.get("dijital_onay_tarihi", "") if yuklenen_tk else "")
        onaylayan_son_ad = (yuklenen_tk.get("dijital_onaylayan") if (yuklenen_tk and onay_durumu_tk == "ONAYLANDI") else "") or tk_onaylayan_kisi.strip() or tk_yetkili_temiz or "-"

     

        if kayitli_imza_b64:
            imza_ic_gorsel = f'<img src="{kayitli_imza_b64}" style="max-width: 240px; max-height: 85px; object-fit: contain; display: block; margin: 0 auto;" /><div style="font-size: 9.5px; color: #16A34A; font-weight: 700; margin-top: 2px;">✅ Dijital Onaylandı ({onay_tarihi_tk})</div>'
        elif aktif_onay_url_tk:
            imza_ic_gorsel = f'<a href="{aktif_onay_url_tk}" target="_blank" style="display: inline-block; background: #0284C7; color: #FFFFFF; text-decoration: none; padding: 6px 14px; border-radius: 5px; font-size: 11px; font-weight: 700; margin-top: 14px;">✍️ Teklifi Onaya Geç</a>'
        else:
            imza_ic_gorsel = '<div style="height: 58px;"></div>'

        imza_blok_html = (
            f'<div style="display: flex; flex-direction: column; align-items: center; margin: 12px 0 14px 0; font-size: 11.5px;">'
            f'<div style="width: 310px; max-width: 100%; border: 1.5px solid #334155; background: #FFFFFF; padding: 8px 12px;">'
            f'<div style="text-align: center; font-weight: 800; color: #0F172A; font-size: 12px; margin-bottom: 5px;">TEKLİFİ ONAYLAYAN</div>'
            f'<div style="color: #1E293B; margin-bottom: 2px;"><b>Firma:</b> {tk_gorunen_firma}</div>'
            f'<div style="color: #1E293B;"><b>Yetkili:</b> {onaylayan_son_ad}</div>'
            f'</div>'
            f'<div style="width: 310px; max-width: 100%; border: 1.5px solid #334155; border-top: none; background: #FFFFFF; min-height: 78px; padding: 6px 10px; text-align: center;">'
            f'{imza_ic_gorsel}'
            f'</div>'
            f'<div style="font-size: 11px; color: #475569; font-weight: 600; margin-top: 4px;">imza alanı</div>'
            f'</div>'
        )


        if "Word" in tk_belge_format:
            w_satirlar_html = ""
            for idx_k, klm in enumerate(gecerli_kalemler, 1):
                w_satirlar_html += (
                    f'<tr>'
                    f'<td style="border: 1px solid #94A3B8; padding: 6px 8px; text-align: center; color: #0F172A;">{idx_k}</td>'
                    f'<td style="border: 1px solid #94A3B8; padding: 6px 8px; color: #0F172A;">{klm["Hizmet / Malzeme Açıklaması"]}</td>'
                    f'<td style="border: 1px solid #94A3B8; padding: 6px 8px; text-align: center; color: #0F172A;">{klm["Miktar"]:g} {klm["Birim"]}</td>'
                    f'<td style="border: 1px solid #94A3B8; padding: 6px 8px; text-align: right; color: #0F172A;">{para_fmt(klm["Birim Fiyat"])}</td>'
                    f'<td style="border: 1px solid #94A3B8; padding: 6px 8px; text-align: right; color: #0F172A; font-weight: 600;">{para_fmt(klm["Tutar"])}</td>'
                    f'</tr>'
                )
            if not w_satirlar_html:
                w_satirlar_html = '<tr><td colspan="5" style="border: 1px solid #94A3B8; padding: 10px; text-align: center; color: #64748B;">Alttaki tabloya kalem ekleyin...</td></tr>'

            word_onizleme_html = (
                f'<div style="background: #FFFFFF; color: #0F172A; border: 1px solid #CBD5E1; border-radius: 4px; padding: 24px; box-shadow: 0 6px 18px rgba(0,0,0,0.2);">'
                f'<div style="background: #0F172A; border-radius: 6px; padding: 12px 16px; margin-bottom: 14px; border-bottom: 3px solid #00E5FF;">'
                f'<div style="display: flex; align-items: center; gap: 12px; padding-bottom: 8px; border-bottom: 1px solid #334155;">'
                f'{tk_logo_html}'
                f'<div>'
                f'<div style="font-size: 18px; font-weight: 800; color: #FFFFFF;">BULUŞ OTOMASYON</div>'
                f'<div style="font-size: 9.5px; color: #00E5FF; font-weight: 700;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</div>'
                f'<div style="font-size: 9.5px; color: #CBD5E1;">Marka Bağımsız Garantili Onarım • %99 PLC Program Yedekleme Başarısı</div>'
                f'</div></div>'
                f'<div style="display: flex; justify-content: space-between; align-items: center; padding-top: 8px; font-size: 11px;">'
                f'<span style="border: 1px solid #00E5FF; color: #00E5FF; padding: 2px 8px; border-radius: 3px; font-weight: 700;">FİYAT TEKLİF FORMU</span>'
                f'<span style="color: #E2E8F0;">Teklif No: <b>{tk_no}</b> | Tarih: <b>{tk_tarih}</b></span>'
                f'</div></div>'
                f'<div style="margin-bottom: 12px; font-size: 12.5px; line-height: 1.5;">'
                f'<div style="font-size: 14.5px; font-weight: 800; color: #0F172A;">{tk_gorunen_firma}</div>'
                f'<div style="color: #334155; font-size: 11.5px;">{tk_adres}{f" | E-Posta: {tk_email_temiz}" if tk_email_temiz else ""}</div>'
                f'<div style="color: #0284C7; font-weight: 700; margin-top: 6px;">{tk_hitap_str}</div>'
                f'{f"<div style=\'color: #1E293B; font-size: 12px; margin-top: 4px;\'>{sunus_html}</div>" if sunus_html else ""}'
                f'</div>'
                f'<table style="width: 100%; border-collapse: collapse; font-size: 12px; margin-bottom: 12px;">'
                f'<thead><tr style="background: #F1F5F9; color: #0F172A;">'
                f'<th style="border: 1px solid #94A3B8; padding: 6px 8px; width: 34px; text-align: center;">No</th>'
                f'<th style="border: 1px solid #94A3B8; padding: 6px 8px; text-align: left;">Hizmet / Malzeme Açıklaması</th>'
                f'<th style="border: 1px solid #94A3B8; padding: 6px 8px; width: 80px; text-align: center;">Miktar</th>'
                f'<th style="border: 1px solid #94A3B8; padding: 6px 8px; width: 100px; text-align: right;">Birim Fiyat</th>'
                f'<th style="border: 1px solid #94A3B8; padding: 6px 8px; width: 105px; text-align: right;">Toplam</th>'
                f'</tr></thead><tbody>{w_satirlar_html}</tbody></table>'
                f'<div style="text-align: right; font-size: 12.5px; line-height: 1.55; margin-bottom: 12px; color: #0F172A;">'
                f'<div>Ara Toplam: {para_fmt(ara_toplam)}</div>'
                f'{f"<div style=\'color:#DC2626;\'>İskonto: -{para_fmt(tk_iskonto)}</div>" if tk_iskonto > 0 else ""}'
                f'<div>KDV (%{tk_kdv_oran}): {para_fmt(kdv_tutari)}</div>'
                f'<div style="font-size: 14px; font-weight: 800; color: #0284C7;">GENEL TOPLAM: {para_fmt(genel_toplam)}</div>'
                f'</div>'
                f'<div style="font-size: 11.5px; color: #1E293B; margin-bottom: 12px; line-height: 1.45;">'
                f'<div style="font-weight: 800; margin-bottom: 2px;">TİCARİ ŞARTLAR & GARANTİ KOŞULLARI:</div>'
                f'<div>{sartlar_html}</div>'
                f'</div>'
                f'{imza_blok_html}'
                f'<div style="border-top: 1px solid #CBD5E1; padding-top: 8px; font-size: 11px; color: #475569;">'
                f'<div>Bülent Görgü | GSM: 0(536) 887 27 25 | Tel: 0(216) 393 14 04 | bulent@bulusotomasyon.com</div>'
                f'<div>Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL | https://bulusotomasyon.com</div>'
                f'</div></div>'
            )
            components.html(f"<div style='font-family: \"Segoe UI\", sans-serif;'>{word_onizleme_html}</div>", height=470, scrolling=True)





        else:
            p_satirlar_html = ""
            for idx_k, klm in enumerate(gecerli_kalemler, 1):
                bg_renk = "#F8FAFC" if idx_k % 2 == 1 else "#FFFFFF"
                p_satirlar_html += (
                    f'<div style="display: flex; align-items: center; background: {bg_renk}; padding: 7px 8px; font-size: 12px;">'
                    f'<div style="width: 34px; text-align: center; color: #475569; flex-shrink: 0;">{idx_k}</div>'
                    f'<div style="flex: 1; color: #0F172A; font-weight: 500; padding-right: 8px;">{klm["Hizmet / Malzeme Açıklaması"]}</div>'
                    f'<div style="width: 75px; text-align: center; color: #334155; flex-shrink: 0;">{klm["Miktar"]:g} {klm["Birim"]}</div>'
                    f'<div style="width: 95px; text-align: right; color: #334155; flex-shrink: 0;">{para_fmt(klm["Birim Fiyat"])}</div>'
                    f'<div style="width: 100px; text-align: right; color: #0F172A; font-weight: 700; flex-shrink: 0;">{para_fmt(klm["Tutar"])}</div>'
                    f'</div>'
                )
            if not p_satirlar_html:
                p_satirlar_html = '<div style="padding: 12px; text-align: center; color: #94A3B8; font-size: 12px;">Alttaki tabloya kalem ekleyin...</div>'

            iskonto_div_html = f'<div style="display: flex; justify-content: space-between; padding: 4px 10px; color: #DC2626;"><span>İskonto:</span><span style="font-weight: 600;">-{para_fmt(tk_iskonto)}</span></div>' if tk_iskonto > 0 else ""

            pdf_onizleme_html = (
                f'<div style="background: #FFFFFF; color: #0F172A; border: 1px solid #CBD5E1; border-radius: 10px; padding: 24px; box-shadow: 0 10px 25px rgba(0,0,0,0.35);">'
                f'<div style="background: linear-gradient(135deg, #0F172A 0%, #1E293B 100%); border-radius: 8px; padding: 14px 18px; margin-bottom: 14px; border-bottom: 3px solid #00E5FF;">'
                f'<div style="display: flex; align-items: center; gap: 14px; padding-bottom: 10px; border-bottom: 1px solid rgba(255,255,255,0.12);">'
                f'{tk_logo_html}'
                f'<div>'
                f'<div style="font-size: 19px; font-weight: 800; color: #FFFFFF; letter-spacing: 0.4px;">BULUŞ OTOMASYON</div>'
                f'<div style="font-size: 9.8px; color: #00E5FF; letter-spacing: 0.7px; font-weight: 700;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</div>'
                f'<div style="font-size: 9.8px; color: #CBD5E1; margin-top: 2px;">Marka Bağımsız Garantili Onarım &nbsp;•&nbsp; %99 PLC Program Yedekleme Başarısı</div>'
                f'</div></div>'
                f'<div style="display: flex; justify-content: space-between; align-items: center; padding-top: 9px; font-size: 11.5px;">'
                f'<span style="background: rgba(0, 229, 255, 0.14); border: 1px solid rgba(0, 229, 255, 0.45); color: #00E5FF; padding: 3px 10px; border-radius: 4px; font-weight: 800; letter-spacing: 0.8px; font-size: 10.5px;">FİYAT TEKLİF FORMU</span>'
                f'<span style="color: #E2E8F0;"><span style="color: #94A3B8;">Teklif No:</span> <b style="color: #FFFFFF;">{tk_no}</b> &nbsp;&nbsp;<span style="color: #475569;">|</span>&nbsp;&nbsp; <span style="color: #94A3B8;">Tarih:</span> <b style="color: #FFFFFF;">{tk_tarih}</b></span>'
                f'</div></div>'
                f'<div style="background: #F8FAFC; border-radius: 6px; padding: 10px 14px; margin-bottom: 14px; font-size: 12.5px;">'
                f'<div style="font-size: 14.5px; font-weight: 800; color: #0F172A;">{tk_gorunen_firma}</div>'
                f'{f"<div style=\'color: #475569; margin-top: 2px;\'>{tk_adres}" + (f" &nbsp;|&nbsp; E-Posta: {tk_email_temiz}" if tk_email_temiz else "") + "</div>" if (tk_adres.strip() or tk_email_temiz) else ""}'
                f'<div style="color: #0284C7; font-weight: 700; margin-top: 6px;">{tk_hitap_str}</div>'
                f'{f"<div style=\'color: #1E293B; font-size: 12px; margin-top: 4px; line-height: 1.45;\'>{sunus_html}</div>" if sunus_html else ""}'
                f'</div>'
                f'<div style="margin-bottom: 12px;">'
                f'<div style="display: flex; align-items: center; background: #0F172A; color: #FFFFFF; padding: 8px; font-size: 12px; font-weight: 700;">'
                f'<div style="width: 34px; text-align: center; flex-shrink: 0;">No</div>'
                f'<div style="flex: 1; text-align: left;">Hizmet / Malzeme Açıklaması</div>'
                f'<div style="width: 75px; text-align: center; flex-shrink: 0;">Miktar</div>'
                f'<div style="width: 95px; text-align: right; flex-shrink: 0;">Birim Fiyat</div>'
                f'<div style="width: 100px; text-align: right; flex-shrink: 0;">Toplam</div>'
                f'</div>{p_satirlar_html}</div>'
                f'<div style="display: flex; justify-content: flex-end; margin-bottom: 14px;">'
                f'<div style="width: 250px; font-size: 12.5px; background: #F1F5F9; border-radius: 6px; overflow: hidden;">'
                f'<div style="display: flex; justify-content: space-between; padding: 5px 10px; color: #334155;"><span>Ara Toplam:</span><span style="font-weight: 600;">{para_fmt(ara_toplam)}</span></div>'
                f'{iskonto_div_html}'
                f'<div style="display: flex; justify-content: space-between; padding: 5px 10px; color: #334155;"><span>KDV (%{tk_kdv_oran}):</span><span style="font-weight: 600;">{para_fmt(kdv_tutari)}</span></div>'
                f'<div style="display: flex; justify-content: space-between; padding: 7px 10px; background: #0F172A; color: #FFFFFF; font-weight: 800;"><span>GENEL TOPLAM:</span><span style="color: #38BDF8;">{para_fmt(genel_toplam)}</span></div>'
                f'</div></div>'
                f'<div style="background: #FEFCE8; border-left: 4px solid #EAB308; padding: 9px 12px; border-radius: 4px; font-size: 11.5px; color: #713F12; margin-bottom: 12px;">'
                f'<div style="font-weight: 800; margin-bottom: 3px;">TİCARİ ŞARTLAR & GARANTİ KOŞULLARI</div>{sartlar_html}</div>'
                f'{imza_blok_html}'
                f'<div style="padding: 10px 12px; background: #0F172A; color: #F8FAFC; border-radius: 6px; font-size: 11px;">'
                f'<div style="font-weight: 700; color: #00E5FF;">Bülent Görgü  |  7/24 Teknik Destek & Proje Koordinatörü</div>'
                f'<div>GSM: 0(536) 887 27 25  •  Tel: 0(216) 393 14 04  •  E-Posta: bulent@bulusotomasyon.com</div>'
                f'<div style="margin-top: 3px;"><a href="{tk_harita_url}" target="_blank" rel="noopener noreferrer" style="color: #94A3B8; text-decoration: none;">📍 Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL</a>  |  <a href="https://bulusotomasyon.com" target="_blank" rel="noopener noreferrer" style="color: #38BDF8; text-decoration: none;">https://bulusotomasyon.com</a></div>'
                f'</div></div>'
            )
            components.html(f"<div style='font-family: \"Segoe UI\", sans-serif;'>{pdf_onizleme_html}</div>", height=470, scrolling=True)











        def teklif_yuvarlak_logo():
            if not os.path.exists("logo.png"):
                return None
            from PIL import Image, ImageDraw, ImageFilter
            boyut = 300
            tuval = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            parlama = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            ImageDraw.Draw(parlama).ellipse((24, 24, boyut - 24, boyut - 24), fill=(0, 229, 255, 140))
            parlama = parlama.filter(ImageFilter.GaussianBlur(14))
            tuval = Image.alpha_composite(tuval, parlama)

            beyaz_zemin = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            ImageDraw.Draw(beyaz_zemin).ellipse((36, 36, boyut - 36, boyut - 36), fill=(255, 255, 255, 255))
            tuval = Image.alpha_composite(tuval, beyaz_zemin)

            ham_logo = Image.open("logo.png").convert("RGBA")
            ic_boyut = 200
            ham_logo = ham_logo.resize((ic_boyut, ic_boyut), Image.Resampling.LANCZOS)
            maske = Image.new("L", (ic_boyut, ic_boyut), 0)
            ImageDraw.Draw(maske).ellipse((0, 0, ic_boyut, ic_boyut), fill=255)
            ofset = (boyut - ic_boyut) // 2
            tuval.paste(ham_logo, (ofset, ofset), maske)

            cerceve = Image.new("RGBA", (boyut, boyut), (0, 0, 0, 0))
            ImageDraw.Draw(cerceve).ellipse((36, 36, boyut - 36, boyut - 36), outline=(0, 229, 255, 255), width=8)
            tuval = Image.alpha_composite(tuval, cerceve)

            t_buf = io.BytesIO()
            tuval.save(t_buf, format="PNG")
            t_buf.seek(0)
            return t_buf

        def teklif_pdf_olustur():
            from reportlab.lib.utils import ImageReader
            import textwrap
            tampon = io.BytesIO()
            c = canvas.Canvas(tampon, pagesize=A4)
            genislik, yukseklik = A4

            font_normal = "Helvetica"
            font_kalin = "Helvetica-Bold"
            olasi_fontlar = [
                ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
                ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            ]
            for f_reg, f_bld in olasi_fontlar:
                if os.path.exists(f_reg) and os.path.exists(f_bld):
                    pdfmetrics.registerFont(TTFont("TRFont", f_reg))
                    pdfmetrics.registerFont(TTFont("TRFontBold", f_bld))
                    font_normal = "TRFont"
                    font_kalin = "TRFontBold"
                    break

             # Tek parça kurumsal koyu lacivert antet bloğu
            c.setFillColor(colors.HexColor("#0F172A"))
            c.rect(0, yukseklik - 108, genislik, 108, fill=1, stroke=0)

            # Alt kenarda neon mavi vurgu çizgisi
            c.setFillColor(colors.HexColor("#00E5FF"))
            c.rect(0, yukseklik - 110, genislik, 2.5, fill=1, stroke=0)

            logo_b = teklif_yuvarlak_logo()
            if logo_b:
                c.drawImage(ImageReader(logo_b), 42, yukseklik - 70, width=52, height=52, mask="auto")

            c.setFillColor(colors.white)
            c.setFont(font_kalin, 18)
            c.drawString(104, yukseklik - 35, "BULUŞ OTOMASYON")
            c.setFillColor(colors.HexColor("#00E5FF"))
            c.setFont(font_kalin, 8.8)
            c.drawString(104, yukseklik - 50, "ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ")
            c.setFillColor(colors.HexColor("#CBD5E1"))
            c.setFont(font_normal, 8)
            c.drawString(104, yukseklik - 65, "Marka Bağımsız Garantili Onarım  •  %99 PLC Program Yedekleme Başarısı")

            # Logo ile alt bilgi satırı arasında ince ayraç çizgisi
            c.setStrokeColor(colors.HexColor("#334155"))
            c.setLineWidth(0.7)
            c.line(42, yukseklik - 79, genislik - 42, yukseklik - 79)

            # Sol altta zarif çerçeveli FİYAT TEKLİF FORMU rozeti
            c.setFillColor(colors.HexColor("#1E293B"))
            c.setStrokeColor(colors.HexColor("#00E5FF"))
            c.setLineWidth(0.8)
            c.roundRect(42, yukseklik - 101, 132, 16, 3, fill=1, stroke=1)
            c.setFillColor(colors.HexColor("#00E5FF"))
            c.setFont(font_kalin, 8.5)
            c.drawCentredString(108, yukseklik - 96, "FİYAT TEKLİF FORMU")

            # Sağ altta temiz hizalanmış Teklif No ve Tarih
            c.setFillColor(colors.HexColor("#E2E8F0"))
            c.setFont(font_normal, 8.8)
            c.drawRightString(genislik - 42, yukseklik - 96, f"Teklif No: {tk_no}    |    Tarih: {tk_tarih}")


            sunus_satirlari_pdf = []
            for s_par in tk_sunus_metni.split("\n"):
                if s_par.strip():
                    sunus_satirlari_pdf.extend(textwrap.wrap(s_par.strip(), width=88))

            musteri_kutu_h = 62 + (len(sunus_satirlari_pdf) * 11.5)
            y = yukseklik - 118
            c.setFillColor(colors.HexColor("#F8FAFC"))
            c.roundRect(42, y - musteri_kutu_h + 6, genislik - 84, musteri_kutu_h, 5, fill=1, stroke=0)

            c.setFillColor(colors.HexColor("#0F172A"))
            c.setFont(font_kalin, 12)
            c.drawString(52, y - 10, tk_gorunen_firma)

            c.setFillColor(colors.HexColor("#475569"))
            c.setFont(font_normal, 8.6)
            adres_mail_pdf = f"{tk_adres[:88]}"

            if tk_email_temiz:
                adres_mail_pdf += f"   |   E-Posta: {tk_email_temiz}"
            c.drawString(52, y - 26, adres_mail_pdf)


            c.setFillColor(colors.HexColor("#0284C7"))
            c.setFont(font_kalin, 9.8)
            c.drawString(52, y - 51, f"{tk_hitap_str}")


            c.setFillColor(colors.HexColor("#1E293B"))
            c.setFont(font_normal, 8.5)
            sy_giris = y - 64
            for s_sat in sunus_satirlari_pdf:
                c.drawString(52, sy_giris, s_sat)
                sy_giris -= 11.5

            y -= (musteri_kutu_h + 12)
            c.setFillColor(colors.HexColor("#0F172A"))
            c.rect(42, y - 18, genislik - 84, 22, fill=1, stroke=0)
            c.setFillColor(colors.white)
            c.setFont(font_kalin, 8.8)
            c.drawString(48, y - 11, "No")
            c.drawString(75, y - 11, "Hizmet / Malzeme Açıklaması")
            c.drawRightString(genislik - 195, y - 11, "Miktar")
            c.drawRightString(genislik - 120, y - 11, "Birim Fiyat")
            c.drawRightString(genislik - 48, y - 11, "Toplam")

            y -= 20
            for idx_p, klm in enumerate(gecerli_kalemler, 1):
                aciklama_sat = textwrap.wrap(klm["Hizmet / Malzeme Açıklaması"], width=52) or [""]
                satir_h = max(20, len(aciklama_sat) * 12 + 8)
                if idx_p % 2 == 1:
                    c.setFillColor(colors.HexColor("#F8FAFC"))
                    c.rect(42, y - satir_h + 2, genislik - 84, satir_h, fill=1, stroke=0)

                c.setFillColor(colors.HexColor("#334155"))
                c.setFont(font_normal, 8.8)
                c.drawString(50, y - 12, str(idx_p))
                ty = y - 12
                for s_line in aciklama_sat:
                    c.drawString(75, ty, s_line)
                    ty -= 12

                c.drawRightString(genislik - 195, y - 12, f"{klm['Miktar']:g} {klm['Birim']}")
                c.drawRightString(genislik - 120, y - 12, para_fmt(klm["Birim Fiyat"]))
                c.setFont(font_kalin, 8.8)
                c.setFillColor(colors.HexColor("#0F172A"))
                c.drawRightString(genislik - 48, y - 12, para_fmt(klm["Tutar"]))
                y -= satir_h

            y -= 8
            kutu_x = genislik - 230
            c.setFillColor(colors.HexColor("#F1F5F9"))
            c.rect(kutu_x, y - 60, 188, 62, fill=1, stroke=0)
            c.setFillColor(colors.HexColor("#334155"))
            c.setFont(font_normal, 9)
            c.drawString(kutu_x + 8, y - 13, "Ara Toplam:")
            c.drawRightString(genislik - 48, y - 13, para_fmt(ara_toplam))
            if tk_iskonto > 0:
                c.setFillColor(colors.HexColor("#DC2626"))
                c.drawString(kutu_x + 8, y - 27, "İskonto:")
                c.drawRightString(genislik - 48, y - 27, f"-{para_fmt(tk_iskonto)}")
            c.setFillColor(colors.HexColor("#334155"))
            c.drawString(kutu_x + 8, y - 40, f"KDV (%{tk_kdv_oran}):")
            c.drawRightString(genislik - 48, y - 40, para_fmt(kdv_tutari))

            c.setFillColor(colors.HexColor("#0F172A"))
            c.rect(kutu_x, y - 62, 188, 19, fill=1, stroke=0)
            c.setFillColor(colors.white)
            c.setFont(font_kalin, 9.5)
            c.drawString(kutu_x + 8, y - 56, "GENEL TOPLAM:")
            c.setFillColor(colors.HexColor("#38BDF8"))
            c.drawRightString(genislik - 48, y - 56, para_fmt(genel_toplam))

            y -= 76
            sart_satirlari = []
            for ham_s in tk_sartlar.split("\n"):
                if ham_s.strip():
                    sart_satirlari.extend(textwrap.wrap(ham_s.strip(), width=92))
            if sart_satirlari:
                sart_h = 18 + len(sart_satirlari) * 11
                c.setFillColor(colors.HexColor("#FEF9C3"))
                c.roundRect(42, y - sart_h + 10, genislik - 84, sart_h, 5, fill=1, stroke=0)
                c.setFillColor(colors.HexColor("#854D0E"))
                c.setFont(font_kalin, 8.8)
                c.drawString(50, y - 2, "TİCARİ ŞARTLAR & GARANTİ KOŞULLARI:")
                c.setFont(font_normal, 8.1)
                sy = y - 14
                for sl in sart_satirlari:
                    c.drawString(50, sy, sl)
                    sy -= 11
                y -= (sart_h + 8)

            # Ortalanmış Tek "TEKLİFİ ONAYLAYAN" Kutusu + Dijital İmza + Yazıcıda Çıkmayan Dijital Onay Butonu
            kutu_w_pdf = 250
            kutu_x_pdf = (genislik - kutu_w_pdf) / 2
            ust_h_pdf = 44
            alt_h_pdf = 66

            # Üst Kutu (Başlık + Firma + Yetkili)
            c.setFillColor(colors.white)
            c.setStrokeColor(colors.HexColor("#334155"))
            c.setLineWidth(1.0)
            c.rect(kutu_x_pdf, y - ust_h_pdf + 8, kutu_w_pdf, ust_h_pdf, fill=1, stroke=1)

            c.setFillColor(colors.HexColor("#0F172A"))
            c.setFont(font_kalin, 9.2)
            c.drawCentredString(genislik / 2, y - 4, "TEKLİFİ ONAYLAYAN")

            c.setFont(font_normal, 8.5)
            c.setFillColor(colors.HexColor("#1E293B"))
            c.drawString(kutu_x_pdf + 8, y - 18, f"Firma: {tk_gorunen_firma[:38]}")
            c.drawString(kutu_x_pdf + 8, y - 31, f"Yetkili: {onaylayan_son_ad[:38]}")

            # Alt Kutu (İmza Alanı)
            alt_y_pdf = y - ust_h_pdf - alt_h_pdf + 8
            c.setFillColor(colors.white)
            c.rect(kutu_x_pdf, alt_y_pdf, kutu_w_pdf, alt_h_pdf, fill=1, stroke=1)

            if kayitli_imza_b64 and "," in kayitli_imza_b64:
                try:
                    import base64 as _b64_imz_pdf
                    imz_bytes = _b64_imz_pdf.b64decode(kayitli_imza_b64.split(",", 1)[1])
                    c.drawImage(ImageReader(io.BytesIO(imz_bytes)), kutu_x_pdf + 45, alt_y_pdf + 14, width=160, height=48, preserveAspectRatio=True, mask="auto")
                    c.setFillColor(colors.HexColor("#16A34A"))
                    c.setFont(font_kalin, 7.5)
                    c.drawCentredString(genislik / 2, alt_y_pdf + 4, f"Dijital Onaylandı: {onay_tarihi_tk}")
                except Exception:
                    pass

            elif aktif_onay_url_tk:
                btn_w_p, btn_h_p = 164, 24
                btn_x_p = (genislik - btn_w_p) / 2
                btn_y_p = alt_y_pdf + (alt_h_pdf - btn_h_p) / 2
                c.setFillColor(colors.HexColor("#0284C7"))
                c.setStrokeColor(colors.HexColor("#0369A1"))
                c.setLineWidth(1.0)
                c.roundRect(btn_x_p, btn_y_p, btn_w_p, btn_h_p, 5, fill=1, stroke=1)
                c.setFillColor(colors.white)
                c.setFont(font_kalin, 9.0)
                c.drawCentredString(genislik / 2, btn_y_p + 8, "TEKLİFİ ONAYA GEÇ  ➜")
                c.linkURL(aktif_onay_url_tk, (btn_x_p, btn_y_p, btn_x_p + btn_w_p, btn_y_p + btn_h_p), relative=0)


            c.setFillColor(colors.HexColor("#475569"))
            c.setFont(font_normal, 8.5)
            c.drawCentredString(genislik / 2, alt_y_pdf - 11, "imza alanı")




            c.setFillColor(colors.HexColor("#0F172A"))
            c.rect(0, 0, genislik, 64, fill=1, stroke=0)
            c.setFillColor(colors.HexColor("#00E5FF"))
            c.setFont(font_kalin, 9.5)
            c.drawString(42, 42, "Bülent Görgü  |  7/24 Teknik Destek & Proje Koordinatörü")
            c.setFillColor(colors.white)
            c.setFont(font_normal, 9)
            c.drawString(42, 26, "GSM: 0(536) 887 27 25   |   Tel: 0(216) 393 14 04   |   E-Posta: bulent@bulusotomasyon.com")
            c.setFillColor(colors.HexColor("#94A3B8"))
            c.setFont(font_normal, 8.2)
            c.drawString(42, 11, "Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL  |  https://bulusotomasyon.com")
            c.linkURL(tk_harita_url, (42, 7, 385, 20), relative=0)
            c.linkURL("https://bulusotomasyon.com", (395, 7, 535, 20), relative=0)

            c.save()
            tampon.seek(0)
            return tampon
        


        def teklif_word_olustur():
            from docx import Document
            from docx.shared import Pt, RGBColor, Inches
            from docx.enum.text import WD_ALIGN_PARAGRAPH

            doc = Document()
            doc.styles['Normal'].font.name = 'Segoe UI'
            for sec in doc.sections:
                sec.top_margin = Inches(0.45)
                sec.bottom_margin = Inches(0.45)
                sec.left_margin = Inches(0.55)
                sec.right_margin = Inches(0.55)


            from PIL import Image, ImageDraw, ImageFont

            # PDF ile birebir aynı koyu lacivert + yuvarlak logolu kurumsal antet banner'ı çiz
            bw, bh = 1480, 260
            banner = Image.new("RGB", (bw, bh), (15, 23, 42))
            draw_b = ImageDraw.Draw(banner)

            # En alta neon mavi vurgu çizgisi ve ortaya ince ayraç çizgisi
            draw_b.rectangle((0, bh - 7, bw, bh), fill=(0, 229, 255))
            draw_b.line((45, 185, bw - 45, 185), fill=(51, 65, 85), width=2)

            logo_w_buf = teklif_yuvarlak_logo()
            if logo_w_buf:
                l_img = Image.open(logo_w_buf).convert("RGBA").resize((136, 136), Image.Resampling.LANCZOS)
                banner.paste(l_img, (42, 26), l_img)

            f_b_kalin_28 = ImageFont.load_default()
            f_b_kalin_18 = ImageFont.load_default()
            f_b_normal_17 = ImageFont.load_default()
            for fp_b, fp_n in [
                ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                ("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            ]:
                if os.path.exists(fp_b) and os.path.exists(fp_n):
                    f_b_kalin_28 = ImageFont.truetype(fp_b, 42)
                    f_b_kalin_18 = ImageFont.truetype(fp_b, 21)
                    f_b_normal_17 = ImageFont.truetype(fp_n, 20)
                    break

            draw_b.text((202, 34), "BULUŞ OTOMASYON", fill=(255, 255, 255), font=f_b_kalin_28)
            draw_b.text((202, 88), "ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ", fill=(0, 229, 255), font=f_b_kalin_18)
            draw_b.text((202, 122), "Marka Bağımsız Garantili Onarım  •  %99 PLC Program Yedekleme Başarısı", fill=(203, 213, 225), font=f_b_normal_17)

            # Alt şerit: Sol tarafta FİYAT TEKLİF FORMU rozeti, sağ tarafta Teklif No ve Tarih
            draw_b.rounded_rectangle((45, 198, 330, 238), radius=6, fill=(30, 41, 59), outline=(0, 229, 255), width=2)
            draw_b.text((68, 207), "FİYAT TEKLİF FORMU", fill=(0, 229, 255), font=f_b_kalin_18)

            sag_bilgi = f"Teklif No: {tk_no}    |    Tarih: {tk_tarih}"
            bbox_s = draw_b.textbbox((0, 0), sag_bilgi, font=f_b_normal_17)
            sag_w = bbox_s[2] - bbox_s[0]
            draw_b.text((bw - 45 - sag_w, 208), sag_bilgi, fill=(226, 232, 240), font=f_b_normal_17)

            b_stream = io.BytesIO()
            banner.save(b_stream, format="PNG")
            b_stream.seek(0)

            p_baslik = doc.add_paragraph()
            p_baslik.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_baslik.paragraph_format.space_before = Pt(0)
            p_baslik.paragraph_format.space_after = Pt(6)
            p_baslik.add_run().add_picture(b_stream, width=Inches(7.15))



            p_musteri = doc.add_paragraph()
            p_musteri.paragraph_format.space_before = Pt(6)
            p_musteri.paragraph_format.space_after = Pt(6)
            rm1 = p_musteri.add_run(f"{tk_gorunen_firma}\n")
            rm1.bold = True
            rm1.font.size = Pt(13)
            w_iletisim = f"{tk_adres}"

            if tk_email_temiz:
                w_iletisim += f"  |  E-Posta: {tk_email_temiz}"

            rm_adr = p_musteri.add_run(f"{w_iletisim}\n\n")
            rm_adr.font.size = Pt(9.2)
            rm_adr.font.color.rgb = RGBColor(71, 85, 105)

            rm2 = p_musteri.add_run(f"{tk_hitap_str}\n")

            rm2.bold = True
            rm2.font.size = Pt(10.5)
            rm2.font.color.rgb = RGBColor(2, 132, 199)
            if tk_sunus_metni.strip():
                rm_sunus = p_musteri.add_run(tk_sunus_metni.strip())
                rm_sunus.font.size = Pt(9.5)
                rm_sunus.font.color.rgb = RGBColor(30, 41, 59)

            tbl = doc.add_table(rows=1, cols=5)
            tbl.style = 'Table Grid'
            basliklar = ["No", "Hizmet / Malzeme Açıklaması", "Miktar", "Birim Fiyat", "Toplam"]
            for i_b, b_txt in enumerate(basliklar):
                cell = tbl.rows[0].cells[i_b]
                cell.text = b_txt
                for p in cell.paragraphs:
                    for r in p.runs:
                        r.bold = True
                        r.font.size = Pt(9.5)

            for idx_w, klm in enumerate(gecerli_kalemler, 1):
                row_cells = tbl.add_row().cells
                row_cells[0].text = str(idx_w)
                row_cells[1].text = klm["Hizmet / Malzeme Açıklaması"]
                row_cells[2].text = f"{klm['Miktar']:g} {klm['Birim']}"
                row_cells[3].text = para_fmt(klm["Birim Fiyat"])
                row_cells[4].text = para_fmt(klm["Tutar"])

            p_top = doc.add_paragraph()
            p_top.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            p_top.paragraph_format.space_before = Pt(6)
            p_top.paragraph_format.space_after = Pt(6)
            rt1 = p_top.add_run(f"Ara Toplam: {para_fmt(ara_toplam)}\n")
            rt1.font.size = Pt(9.8)
            if tk_iskonto > 0:
                rt_isk = p_top.add_run(f"İskonto: -{para_fmt(tk_iskonto)}\n")
                rt_isk.font.size = Pt(9.8)
                rt_isk.font.color.rgb = RGBColor(220, 38, 38)
            rt2 = p_top.add_run(f"KDV (%{tk_kdv_oran}): {para_fmt(kdv_tutari)}\n")
            rt2.font.size = Pt(9.8)
            rt3 = p_top.add_run(f"GENEL TOPLAM: {para_fmt(genel_toplam)}")
            rt3.bold = True
            rt3.font.size = Pt(11.5)
            rt3.font.color.rgb = RGBColor(2, 132, 199)

            p_sart = doc.add_paragraph()
            p_sart.paragraph_format.space_after = Pt(8)
            rs1 = p_sart.add_run("TİCARİ ŞARTLAR & GARANTİ KOŞULLARI:\n")
            rs1.bold = True
            rs1.font.size = Pt(9.8)
            rs2 = p_sart.add_run(tk_sartlar)
            rs2.font.size = Pt(9.2)


            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn

            def _hucre_kenarlik(cell, cizgili=True):
                tcPr = cell._tc.get_or_add_tcPr()
                tcBorders = OxmlElement('w:tcBorders')
                for yon in ('top', 'bottom', 'left', 'right'):
                    el = OxmlElement(f'w:{yon}')
                    if cizgili:
                        el.set(qn('w:val'), 'single')
                        el.set(qn('w:sz'), '8')
                        el.set(qn('w:space'), '0')
                        el.set(qn('w:color'), '334155')
                    else:
                        el.set(qn('w:val'), 'none')
                    tcBorders.append(el)
                tcPr.append(tcBorders)

            imza_tbl = doc.add_table(rows=2, cols=3)

            tblPr = imza_tbl._tbl.tblPr
            tblBorders = OxmlElement('w:tblBorders')
            for b_name in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
                b_el = OxmlElement(f'w:{b_name}')
                b_el.set(qn('w:val'), 'none')
                tblBorders.append(b_el)
            tblPr.append(tblBorders)





            imza_tbl.autofit = False
            sutun_genislikleri = [Inches(1.75), Inches(3.65), Inches(1.75)]
            for r_i in range(2):
                for c_i in range(3):
                    hucre = imza_tbl.rows[r_i].cells[c_i]
                    hucre.width = sutun_genislikleri[c_i]
                    _hucre_kenarlik(hucre, cizgili=(c_i == 1))

            # Orta Üst Hücre: TEKLİFİ ONAYLAYAN + Firma + Yetkili
            c_ust_imz = imza_tbl.rows[0].cells[1]
            p_u_bas = c_ust_imz.paragraphs[0]
            p_u_bas.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_u_bas.paragraph_format.space_after = Pt(3)
            ru_b = p_u_bas.add_run("TEKLİFİ ONAYLAYAN")
            ru_b.bold = True
            ru_b.font.size = Pt(9.5)

            p_u_det = c_ust_imz.add_paragraph()
            p_u_det.paragraph_format.space_after = Pt(2)
            ru_d = p_u_det.add_run(f"Firma: {tk_gorunen_firma}\nYetkili: {onaylayan_son_ad}")
            ru_d.font.size = Pt(9)

            # Orta Alt Hücre: İmza Görseli (Tam Ortalanmış)
            c_alt_imz = imza_tbl.rows[1].cells[1]
            p_a_imz = c_alt_imz.paragraphs[0]
            p_a_imz.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_a_imz.paragraph_format.space_before = Pt(6)
            p_a_imz.paragraph_format.space_after = Pt(4)

            if kayitli_imza_b64 and "," in kayitli_imza_b64:
                try:
                    import base64 as _b64_w_imz
                    w_imz_bytes = _b64_w_imz.b64decode(kayitli_imza_b64.split(",", 1)[1])
                    run_img = p_a_imz.add_run()
                    run_img.add_picture(io.BytesIO(w_imz_bytes), width=Inches(2.1))
                    p_onay_yazi = c_alt_imz.add_paragraph()
                    p_onay_yazi.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p_onay_yazi.paragraph_format.space_before = Pt(2)
                    p_onay_yazi.paragraph_format.space_after = Pt(2)
                    r_onay_w = p_onay_yazi.add_run(f"✅ Dijital Onaylandı ({onay_tarihi_tk})")
                    r_onay_w.bold = True
                    r_onay_w.font.size = Pt(8)
                    r_onay_w.font.color.rgb = RGBColor(22, 163, 74)
                except Exception:
                    p_a_imz.add_run("\n\n")
            elif aktif_onay_url_tk:

                import docx.opc.constants
                from docx.oxml.shared import qn as _qn_wbtn
                btn_w_img = Image.new("RGBA", (540, 88), (255, 255, 255, 0))
                d_wbtn = ImageDraw.Draw(btn_w_img)
                d_wbtn.rounded_rectangle((6, 6, 534, 82), radius=14, fill=(2, 132, 199), outline=(3, 105, 161), width=3)
                fnt_wbtn = ImageFont.load_default()
                for fp_wb in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
                    if os.path.exists(fp_wb):
                        fnt_wbtn = ImageFont.truetype(fp_wb, 30)
                        break
                d_wbtn.text((270, 44), "TEKLİFİ ONAYA GEÇ  ➜", fill=(255, 255, 255), font=fnt_wbtn, anchor="mm")
                wbtn_buf = io.BytesIO()
                btn_w_img.save(wbtn_buf, format="PNG")
                wbtn_buf.seek(0)

                part_w = p_a_imz.part
                r_id_w = part_w.relate_to(aktif_onay_url_tk, docx.opc.constants.RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
                run_wbtn = p_a_imz.add_run()
                run_wbtn.add_picture(wbtn_buf, width=Inches(2.35))
                drawing_el = run_wbtn._r.find(_qn_wbtn('w:drawing'))
                if drawing_el is not None:
                    docPr = drawing_el.find('.//' + _qn_wbtn('wp:docPr'))
                    if docPr is not None:
                        hlinkClick = OxmlElement('a:hlinkClick')
                        hlinkClick.set(_qn_wbtn('r:id'), r_id_w)
                        docPr.append(hlinkClick)

            else:
                p_a_imz.add_run("\n\n")

            p_imz_alt_etiket = doc.add_paragraph()
            p_imz_alt_etiket.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_imz_alt_etiket.paragraph_format.space_before = Pt(2)
            r_etiket = p_imz_alt_etiket.add_run("imza alanı")
            r_etiket.font.size = Pt(8.5)
            r_etiket.font.color.rgb = RGBColor(100, 116, 139)



            p_alt_w = doc.add_paragraph()
            p_alt_w.paragraph_format.space_before = Pt(10)
            rw_alt = p_alt_w.add_run(
                "Bülent Görgü  |  GSM: 0(536) 887 27 25  |  Tel: 0(216) 393 14 04  |  bulent@bulusotomasyon.com\n"
                "Adres: Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL  |  https://bulusotomasyon.com"
            )
            rw_alt.font.size = Pt(9)
            rw_alt.font.color.rgb = RGBColor(71, 85, 105)

            w_buf = io.BytesIO()
            doc.save(w_buf)
            w_buf.seek(0)
            return w_buf

        tk_dosya_adi = re.sub(r"[^a-zA-Z0-9_-]", "_", ascii_normalize(tk_gorunen_firma)).strip("_") or "Musteri"
        with tk_indir_alani:
            if "PDF" in tk_belge_format:
                st.download_button(
                    label="📥 Teklifi İndir",
                    data=teklif_pdf_olustur(),
                    file_name=f"Bulus_Otomasyon_Teklif_{tk_dosya_adi}_{tk_no}.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True
                )
            else:
                st.download_button(
                    label="📥 Teklifi İndir",
                    data=teklif_word_olustur(),
                    file_name=f"Bulus_Otomasyon_Teklif_{tk_dosya_adi}_{tk_no}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    type="primary",
                    use_container_width=True
                )






    with t_sag_col:
        st.divider()


        GITHUB_YUVARLAK_LOGO_TK = "https://github.com" + "/bg05/musteri-bulucu/blob/main/yuvarlak_logo.png?raw=true"

        tk_mail_govde_aktif = st.session_state.get("tk_mail_govde_inp") or (
            f"Firmamıza göstermiş olduğunuz ilgiye teşekkür ederiz. İşletmeniz için hazırladığımız "
            f"{tk_no} numaralı bakım, onarım ve malzeme fiyat teklifimizi ekte ve aşağıdaki özet tabloda bilginize sunarız.\n\n"
            f"Teklifimizi incelemek ve dijital olarak imzalayıp onaylamak için aşağıdaki mavi butona tıklayabilirsiniz."
        )

        tk_mail_logo_html = f'<img src="{GITHUB_YUVARLAK_LOGO_TK}" width="54" height="54" style="border-radius: 50%; display: block; border: 0; outline: none;" alt="Buluş Otomasyon" />'

        tk_mail_paragraflar = "".join(
            [f'<p style="font-size: 13.5px; color: #334155; line-height: 1.55; margin: 0 0 10px 0;">{s.strip()}</p>' for s in tk_mail_govde_aktif.split("\n") if s.strip()]
        )


        # Mail içine sığan şık teklif özeti tablosu
        tk_ozet_satirlar_mail = ""
        for idx_m_k, klm_m in enumerate(gecerli_kalemler, 1):
            bg_m = "#F8FAFC" if idx_m_k % 2 == 1 else "#FFFFFF"
            tk_ozet_satirlar_mail += (
                f'<tr style="background-color: {bg_m};">'
                f'<td style="padding: 7px 10px; border-bottom: 1px solid #E2E8F0; font-size: 12.5px; color: #0F172A;">{idx_m_k}. {klm_m["Hizmet / Malzeme Açıklaması"]}</td>'
                f'<td style="padding: 7px 10px; border-bottom: 1px solid #E2E8F0; font-size: 12.5px; color: #475569; text-align: center; white-space: nowrap;">{klm_m["Miktar"]:g} {klm_m["Birim"]}</td>'
                f'<td style="padding: 7px 10px; border-bottom: 1px solid #E2E8F0; font-size: 12.5px; color: #0F172A; font-weight: 700; text-align: right; white-space: nowrap;">{para_fmt(klm_m["Tutar"])}</td>'
                f'</tr>'
            )

        # Aktif onay linkini (henüz kaydedilmediyse bile uyarı vermeden) belirle
        mail_onay_link_hedef = aktif_onay_url_tk or (
            ("https://musteri-bulucu-bvvhwdr6tpvtdbz6ujkgru." + "streamlit.app/?onay=" + aktif_onay_kodu_tk)
            if aktif_onay_kodu_tk else ""
        )

        if mail_onay_link_hedef:
            mail_onay_buton_html = (
                f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin: 16px 0 8px 0;">'
                f'<tr><td align="center" style="background-color: #F0F9FF; border: 1.5px dashed #0284C7; border-radius: 8px; padding: 14px 16px;">'
                f'<div style="font-size: 12px; color: #0369A1; font-weight: 700; margin-bottom: 8px;">Teklifi incelemek ve ekrandan dijital imzanızla onaylamak için tıklayın:</div>'
                f'<a href="{mail_onay_link_hedef}" target="_blank" style="display: inline-block; background-color: #0284C7; color: #FFFFFF !important; text-decoration: none; font-size: 13.5px; font-weight: 800; padding: 11px 24px; border-radius: 6px; letter-spacing: 0.3px;">'
                f'<span style="color: #FFFFFF !important;">✍️ TEKLİFİ ONAYA GEÇ &nbsp;➜</span>'
                f'</a>'
                f'</td></tr></table>'
            )
        else:
            mail_onay_buton_html = (
                f'<div style="background-color: #FEF9C3; border-left: 4px solid #EAB308; padding: 9px 12px; border-radius: 4px; font-size: 12px; color: #854D0E; margin: 12px 0;">'
                f'ℹ️ Tıklanabilir <b>"TEKLİFİ ONAYA GEÇ"</b> butonunun aktif olması için önce sol taraftan <b>"💾 Teklifi & Müşteri Notunu Bulut Arşive Kaydet"</b> butonuna basın.'
                f'</div>'
            )

        tk_email_sablon_html = (
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#FEFEFE" style="max-width: 650px; font-family: \'Segoe UI\', Tahoma, Arial, sans-serif; border: 1px solid #CBD5E1; border-radius: 10px; overflow: hidden; background-color: #FEFEFE;">'
            f'<tr><td bgcolor="#0F172A" style="background-color: #0F172A; padding: 15px 18px; border-bottom: 4px solid #00E1FA;">'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td width="60" valign="middle" style="padding: 0;">{tk_mail_logo_html}</td>'
            f'<td valign="middle" style="padding-left: 14px;">'
            f'<div style="font-size: 19px; font-weight: 800; color: #FEFEFE !important; letter-spacing: 0.5px;"><span style="color: #FEFEFE !important;">BULUŞ OTOMASYON</span></div>'
            f'<div style="font-size: 9.5px; font-weight: 700; color: #00E1FA !important; letter-spacing: 0.4px; margin-top: 3px;"><span style="color: #00E1FA !important;">ENDÜSTRİYEL MAKİNA, YAZILIM, OTOMASYON VE ROBOT TEKNOLOJİLERİ</span></div>'
            f'</td>'
            f'<td align="right" valign="middle" style="font-size: 11px; color: #CBD5E1 !important;">'
            f'<span style="color: #CBD5E1 !important;">No: <strong style="color: #FFFFFF !important;">{tk_no}</strong><br>{tk_tarih}</span>'
            f'</td>'
            f'</tr></table></td></tr>'
            f'<tr><td bgcolor="#FEFEFE" style="padding: 20px 22px; color: #1E293B; background-color: #FEFEFE;">'
            f'<div style="font-size: 15px; font-weight: 800; color: #0F172A;">{tk_gorunen_firma}</div>'
            f'<div style="font-size: 13.5px; font-weight: 700; color: #0284C7; margin: 3px 0 12px 0;">{tk_hitap_str}</div>'
            f'{tk_mail_paragraflar}'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border: 1px solid #CBD5E1; border-radius: 6px; overflow: hidden; margin: 12px 0;">'
            f'<tr style="background-color: #0F172A; color: #FFFFFF;">'
            f'<th align="left" style="padding: 7px 10px; font-size: 11.5px; color: #FFFFFF !important;">Hizmet / Malzeme</th>'
            f'<th align="center" style="padding: 7px 10px; font-size: 11.5px; color: #FFFFFF !important;">Miktar</th>'
            f'<th align="right" style="padding: 7px 10px; font-size: 11.5px; color: #FFFFFF !important;">Tutar</th>'
            f'</tr>{tk_ozet_satirlar_mail}'
            f'<tr style="background-color: #F1F5F9;">'
            f'<td colspan="2" align="right" style="padding: 8px 10px; font-size: 12.5px; font-weight: 800; color: #0F172A;">GENEL TOPLAM (KDV Dahil):</td>'
            f'<td align="right" style="padding: 8px 10px; font-size: 13.5px; font-weight: 800; color: #0284C7; white-space: nowrap;">{para_fmt(genel_toplam)}</td>'
            f'</tr></table>'
            f'{mail_onay_buton_html}'
            f'</td></tr>'
            f'<tr><td bgcolor="#0F172A" style="background-color: #0F172A; padding: 14px 22px; color: #FEFEFE;">'
            f'<div style="font-size: 14px; font-weight: 800; color: #FEFEFE !important;"><span style="color: #FEFEFE !important;">Bülent Görgü</span> <span style="font-size: 11px; color: #00E1FA !important; font-weight: 600;">| 7/24 Teknik Destek &amp; Proje Koordinatörü</span></div>'
            f'<div style="font-size: 11.5px; color: #F1F5F9 !important; margin-top: 4px;"><span style="color: #F1F5F9 !important;">GSM: 0(536) 887 27 25 &nbsp;|&nbsp; Tel: 0(216) 393 14 04 &nbsp;|&nbsp; bulent@bulusotomasyon.com</span></div>'
            f'<div style="font-size: 10.5px; color: #CBD5E1 !important; margin-top: 4px;"><a href="{tk_harita_url}" target="_blank" style="color: #CBD5E1 !important; text-decoration: none;">📍 Aydıntepe Mah. Coşkun Sok. No:21 Kat:1 Tuzla / İSTANBUL</a> &nbsp;|&nbsp; <a href="https://bulusotomasyon.com" target="_blank" style="color: #38BDF8 !important; text-decoration: none;">bulusotomasyon.com</a></div>'
            f'</td></tr></table>'
        )

        tk_mail_onizleme_bilesen = f"""
        <div style="font-family: 'Segoe UI', sans-serif; margin: 0; padding: 0;">
            <div style="
                position: sticky;
                top: 0;
                z-index: 999;
                background-color: #0E1117;
                padding: 4px 0 10px 0;
                display: flex;
                justify-content: space-between;
                align-items: center;
                gap: 10px;
            ">
                <span style="font-size: 18px; font-weight: 700; color: #FAFAFA; white-space: nowrap;">6️⃣ E-Posta Görsel Önizleme</span>
                <button onclick="kopyalaTkSablon()" id="btnTkMailKopyala" style="
                    background: linear-gradient(90deg, #0284C7 0%, #0369A1 100%);
                    color: white;
                    border: none;
                    padding: 8px 14px;
                    font-size: 13px;
                    font-weight: 700;
                    border-radius: 7px;
                    cursor: pointer;
                    white-space: nowrap;
                    box-shadow: 0 3px 8px rgba(2, 132, 199, 0.35);
                ">📋 Şablonu Kopyala</button>
            </div>
            <div id="tkSablonAlani">{tk_email_sablon_html}</div>
            <script>
            function kopyalaTkSablon() {{
                const alan = document.getElementById('tkSablonAlani');
                const range = document.createRange();
                range.selectNode(alan);
                window.getSelection().removeAllRanges();
                window.getSelection().addRange(range);
                document.execCommand('copy');
                window.getSelection().removeAllRanges();
                const btn = document.getElementById('btnTkMailKopyala');
                btn.innerText = '✅ Kopyalandı! (Ctrl+V)';
                btn.style.background = '#16A34A';
                setTimeout(() => {{
                    btn.innerText = '📋 Şablonu Kopyala';
                    btn.style.background = 'linear-gradient(90deg, #0284C7 0%, #0369A1 100%)';
                }}, 3000);
            }}
            </script>
        </div>
        """
        components.html(tk_mail_onizleme_bilesen, height=480, scrolling=True)

 
        st.divider()
        st.subheader("6️⃣ Kurumsal Teklif E-Posta Şablonu Düzenleme")
        st.caption("Konu başlığını ve mesaj metnini düzenleyip yukarıdaki önizlemeden tek tıkla kopyalayabilirsiniz.")

        varsayilan_tk_konu = f"{tk_gorunen_firma} Fiyat Teklifimiz ({tk_no}) | Buluş Otomasyon"
        if st.session_state.get("son_tk_mail_imza") != f"{tk_gorunen_firma}_{tk_no}":
            st.session_state["tk_mail_konu_inp"] = varsayilan_tk_konu
            st.session_state["son_tk_mail_imza"] = f"{tk_gorunen_firma}_{tk_no}"

        duzenlenen_tk_konu = st.text_input("📌 E-Posta Konu Başlığı:", key="tk_mail_konu_inp")

        components.html(
            f"""
            <button onclick="navigator.clipboard.writeText({duzenlenen_tk_konu!r}); this.innerText='✅ Konu Başlığı Kopyalandı!'; this.style.backgroundColor='#16A34A'; setTimeout(()=>{{this.innerText='📌 Konu Başlığını Tek Tıkla Kopyala'; this.style.backgroundColor='#334155';}}, 2500);" style="
                background-color: #334155;
                color: white;
                border: none;
                padding: 10px 16px;
                font-size: 13.5px;
                font-weight: 600;
                border-radius: 8px;
                cursor: pointer;
                width: 100%;
                font-family: 'Segoe UI', sans-serif;
            ">📌 Konu Başlığını Tek Tıkla Kopyala</button>
            """,
            height=48
        )

        varsayilan_tk_mail_govde = (
            "Firmamıza göstermiş olduğunuz ilgiye teşekkür ederiz. İşletmeniz için hazırladığımız "
            f"{tk_no} numaralı bakım, onarım ve malzeme fiyat teklifimizi ekte ve aşağıdaki özet tabloda bilginize sunarız.\n\n"
            "Teklifimizi incelemek ve dijital olarak imzalayıp onaylamak için aşağıdaki mavi butona tıklayabilirsiniz."
        )
        tk_mail_govde = st.text_area(
            "✍️ E-Posta Mesaj Metniniz (Dilediğiniz gibi düzenleyebilirsiniz):",
            value=varsayilan_tk_mail_govde,
            height=135,
            key="tk_mail_govde_inp"
        )
