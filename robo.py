"""
Robô de notícias do Os Pentecas
- Lê canais públicos do Telegram (t.me/s/<canal>) e RSS de notícias cristãs
- Filtra propaganda, separa por assunto e escolhe o que postar
- Gera o card (story 1080x1920 / feed 1080x1350)
- Publica no Instagram pela API oficial (grátis)

Uso:
  python robo.py             -> rodada normal (1 story + feed se for horário)
  python robo.py --teste     -> só gera os cards em cards/teste, não posta
"""
import json, os, random, re, sys, time, hashlib, subprocess, textwrap
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops, ImageOps

BASE = Path(__file__).parent
PERFIL = os.getenv("PERFIL", "").strip()  # vazio = Os Pentecas; "tiago" = Instagram pessoal
SUF = f"_{PERFIL}" if PERFIL else ""
CFG = json.loads((BASE / f"config{SUF}.json").read_text(encoding="utf-8"))
TZ = ZoneInfo(CFG["fuso"])
STATE_FILE = BASE / f"estado{SUF}.json"
CARDS = BASE / f"cards{SUF}"
FONT = str(BASE / "fonts" / "Montserrat.ttf")
GRAPH = "https://graph.facebook.com/v21.0"
IG_ID = CFG["instagram_id"]
TOKEN = os.getenv("IG_TOKEN", "")
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
UA = {"User-Agent": "Mozilla/5.0 (RoboPentecas)"}

CATS = {
    "geopolitica": {"nome": "GEOPOLÍTICA", "cor": (47, 128, 237)},
    "tecnologia": {"nome": "TECNOLOGIA", "cor": (142, 68, 173)},
    "politica": {"nome": "POLÍTICA • BRASIL", "cor": (30, 158, 74)},
    "cristao": {"nome": "MUNDO CRISTÃO", "cor": (212, 160, 23)},
    "profecia": {"nome": "SINAIS DOS TEMPOS", "cor": (192, 57, 43)},
    "mercado": {"nome": "MERCADO FINANCEIRO", "cor": (22, 160, 133)},
    "livro": {"nome": "LIVRO O ANTICRISTO", "cor": (220, 0, 0)},
}

MERCADO_CHAVES = ["ibovespa", "dólar", "dolar", "bolsa", "wall street", "fed ", "federal reserve", "juros", "selic",
                  "china", "europa", "bce", "rússia", "russia", "petróleo", "petroleo", "s&p", "nasdaq", "dow jones",
                  "banco central", "inflação", "inflacao", "pib", "tarifa", "ouro", "bitcoin", "estados unidos", "eua",
                  "mercado", "recessão", "euro", "yuan", "rublo", "commodities", "fiscal"]

# ---------------------------------------------------------------- utilidades

def log(*a):
    print(datetime.now(TZ).strftime("%H:%M:%S"), *a, flush=True)


def carregar_estado():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            log("estado.json com problema, recuperando do GitHub:", e)
            subprocess.run(["git", "checkout", "origin/main", "--", STATE_FILE.name], capture_output=True)
            try:
                return json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {"postados": {}, "titulos": [], "feed_horas": [], "dias": {}}


def salvar_estado(st):
    # mantém o arquivo pequeno
    st["titulos"] = st["titulos"][-300:]
    st["feed_horas"] = st["feed_horas"][-50:]
    limite = (datetime.now(timezone.utc) - timedelta(days=4)).timestamp()
    st["postados"] = {k: v for k, v in st["postados"].items() if v > limite}
    st["dias"] = dict(list(st["dias"].items())[-10:])
    cache = st.get("cache_fotos", {})
    for k in sorted(cache, key=lambda k: cache[k]["quando"])[:-25]:
        cache.pop(k, None)
    for v in cache.values():
        v["hits"] = v["hits"][:15]
    STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF‍️←-⇿⬀-⯿]+"
)


def limpar(txt):
    txt = EMOJI_RE.sub("", txt or "")
    txt = re.sub(r"https?://\S+", "", txt)
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n\s*\n+", "\n", txt)
    return txt.strip(" \n-–—:")


def palavras(t):
    return {w for w in re.findall(r"\w{4,}", t.lower())}


def parecido(a, b):
    A, B = palavras(a), palavras(b)
    if not A or not B:
        return False
    return len(A & B) / min(len(A), len(B)) >= 0.6


# ---------------------------------------------------------------- fontes

def ler_telegram(canal):
    url = f"https://t.me/s/{canal}"
    html = requests.get(url, headers=UA, timeout=30).text
    s = BeautifulSoup(html, "html.parser")
    itens = []
    for m in s.select("div.tgme_widget_message[data-post]"):
        corpo = m.select_one(".tgme_widget_message_text")
        if not corpo:
            continue
        bruto = corpo.get_text("\n")
        links = [a.get("href", "") for a in corpo.select("a")]
        tm = m.select_one("time")
        quando = datetime.fromisoformat(tm["datetime"]) if tm and tm.get("datetime") else datetime.now(timezone.utc)
        itens.append({
            "id": "tg:" + m["data-post"],
            "bruto": bruto,
            "texto": limpar(bruto),
            "links": links,
            "quando": quando,
            "canal": canal,
            "origem": "telegram",
        })
    return itens


def ler_rss(url, cristao=True, fonte_exibir="", categoria=""):
    xml = requests.get(url, headers=UA, timeout=30).content
    raiz = ET.fromstring(xml)
    itens = []
    for it in raiz.iter("item"):
        titulo = (it.findtext("title") or "").strip()
        desc = BeautifulSoup(it.findtext("description") or "", "html.parser").get_text(" ")
        link = it.findtext("link") or ""
        data = it.findtext("pubDate")
        try:
            from email.utils import parsedate_to_datetime
            quando = parsedate_to_datetime(data)
            if quando.tzinfo is None:
                quando = quando.replace(tzinfo=TZ)
        except Exception:
            quando = datetime.now(timezone.utc)
        site = re.sub(r"^www\.", "", requests.utils.urlparse(url).netloc)
        itens.append({
            "id": "rss:" + hashlib.md5(link.encode()).hexdigest()[:12],
            "bruto": titulo + "\n" + desc,
            "texto": limpar(titulo + "\n" + desc[:400]),
            "links": [link],
            "quando": quando,
            "canal": site,
            "origem": "rss" if cristao else "rss_noticia",
            "fonte_exibir": fonte_exibir,
            **({"categoria_fixa": "cristao"} if cristao else ({"categoria_fixa": categoria} if categoria else {})),
        })
    return itens


def _item_profecia(titulo, desc, link, quando, fonte, traduzir):
    return {
        "id": "prof:" + hashlib.md5(link.encode()).hexdigest()[:12],
        "bruto": titulo + "\n" + desc,
        "texto": limpar(titulo + "\n" + desc[:600]),
        "links": [link],
        "quando": quando,
        "canal": fonte,
        "origem": "profecia",
        "fonte_exibir": fonte,
        "categoria_fixa": "profecia",
        "traduzir": traduzir,
    }


def ler_prophecy_news_watch(f):
    """Prophecy News Watch não tem RSS: lê as matérias recentes da página inicial."""
    base = "https://www.prophecynewswatch.com/"
    html = requests.get(base, headers=UA, timeout=30).text
    ids = []
    for m in re.finditer(r"article\.cfm\?recent_news_id=(\d+)", html):
        if m.group(1) not in ids:
            ids.append(m.group(1))
    ids = sorted(ids, key=int, reverse=True)[:6]
    itens = []
    for i in ids:
        link = f"{base}article.cfm?recent_news_id={i}"
        try:
            s = BeautifulSoup(requests.get(link, headers=UA, timeout=30).text, "html.parser")
            t = s.find("meta", property="og:title")
            d = s.find("meta", property="og:description")
            if t and t.get("content"):
                itens.append(_item_profecia(t["content"], d.get("content", "") if d else "", link,
                                            datetime.now(timezone.utc), f.get("fonte", ""), True))
        except Exception as e:
            log("Erro lendo Prophecy News Watch:", e)
    return itens


def ler_revelation_scanner(f):
    """Revelation Scanner: lista em JSON de notícias ligadas às profecias."""
    d = requests.get("https://www.revelationscanner.com/scan.json", headers=UA, timeout=30).json()
    itens = []
    for x in d.get("items", [])[:40]:
        try:
            quando = datetime.fromisoformat(x.get("firstSeen", "").replace("Z", "+00:00"))
        except Exception:
            continue
        itens.append(_item_profecia(x.get("title", ""), x.get("summary", ""), x.get("url", ""), quando,
                                    f.get("fonte", ""), True))
    return itens


def ler_profecia():
    itens = []
    for f in CFG.get("fontes_profecia", []):
        try:
            if f.get("tipo") == "pnw":
                itens += ler_prophecy_news_watch(f)
            elif f.get("tipo") == "scanner":
                itens += ler_revelation_scanner(f)
            else:
                for i in ler_rss(f["url"]):
                    titulo = i["bruto"].split("\n")[0]
                    if re.fullmatch(r"\s*\d{1,2} \w{3,9} \d{4}\s*", titulo):  # boletim diário só com a data
                        continue
                    desc = i["bruto"].split("\n", 1)[1] if "\n" in i["bruto"] else ""
                    itens.append(_item_profecia(titulo, desc, i["links"][0], i["quando"],
                                                f.get("fonte", ""), f.get("traduzir", False)))
        except Exception as e:
            log("Erro lendo fonte de profecia", f.get("url") or f.get("tipo"), e)
    return itens


def ler_capital_agora(f):
    """Capital Agora: lista de notícias pelo sitemap e título/resumo pela própria página.
    O site usa proteção contra robôs; se bloquear, simplesmente não traz nada."""
    xml = requests.get("https://capitalagora.com.br/sitemap-noticias.xml", headers=UA, timeout=30).text
    links = re.findall(r"<loc>([^<]+/noticia/[^<]+)</loc>", xml)[:12]
    itens = []
    for link in links:
        r = requests.get(link, headers=UA, timeout=30)
        if r.status_code != 200:
            log("Capital Agora bloqueou a leitura das notícias (código", r.status_code, ")")
            break
        s = BeautifulSoup(r.text, "html.parser")
        t = s.find("meta", property="og:title")
        d = s.find("meta", property="og:description")
        if t and t.get("content"):
            itens.append(_item_mercado(t["content"], d.get("content", "") if d else "", link,
                                       datetime.now(timezone.utc), f.get("fonte", "")))
    return itens


def _item_mercado(titulo, desc, link, quando, fonte):
    return {
        "id": "merc:" + hashlib.md5(link.encode()).hexdigest()[:12],
        "bruto": titulo + "\n" + desc,
        "texto": limpar(titulo + "\n" + desc[:600]),
        "links": [link],
        "quando": quando,
        "canal": fonte,
        "origem": "mercado",
        "fonte_exibir": fonte,
        "categoria_fixa": "mercado",
    }


def ler_mercado():
    itens = []
    for f in CFG.get("fontes_mercado", []):
        try:
            if f.get("tipo") == "capitalagora":
                itens += ler_capital_agora(f)
            else:
                for i in ler_rss(f["url"]):
                    titulo = i["bruto"].split("\n")[0]
                    desc = i["bruto"].split("\n", 1)[1] if "\n" in i["bruto"] else ""
                    itens.append(_item_mercado(titulo, desc, i["links"][0], i["quando"], f.get("fonte", "")))
        except Exception as e:
            log("Erro lendo fonte de mercado", f.get("url") or f.get("tipo"), e)
    # as principais primeiro: mais palavras de mercado mundial no título
    def peso(i):
        t = " " + i["texto"].lower() + " "
        return sum(1 for k in MERCADO_CHAVES if k in t)
    itens = [i for i in itens if peso(i) >= 1]
    itens.sort(key=peso, reverse=True)
    return itens


def ler_portas_abertas():
    """Últimas notícias do site da Portas Abertas (o Telegram deles está parado)."""
    base = CFG.get("portas_abertas_url", "https://portasabertas.org.br/noticias")
    html = requests.get(base, headers=UA, timeout=30).text
    s = BeautifulSoup(html, "html.parser")
    links = []
    for a in s.find_all("a", href=True):
        h = a["href"]
        if "/noticias/" in h and h.rstrip("/").count("/") >= 5 and h not in links:
            links.append(h)
    itens = []
    for url in links[:6]:
        try:
            art = BeautifulSoup(requests.get(url, headers=UA, timeout=30).text, "html.parser")
            meta = lambda p: (art.find("meta", property=p) or {}).get("content", "")
            titulo, desc, data = meta("og:title"), meta("og:description"), meta("article:published_time")
            quando = datetime.fromisoformat(data) if data else datetime.now(timezone.utc)
            if not titulo or quando < datetime.now(timezone.utc) - timedelta(days=21):
                continue
            itens.append({
                "id": "pa:" + hashlib.md5(url.encode()).hexdigest()[:12],
                "bruto": titulo + "\n" + desc,
                "texto": limpar(titulo + "\n" + desc),
                "links": [url], "quando": quando, "canal": "portasabertas.org.br",
                "origem": "portas", "categoria_fixa": "cristao",
                "fonte_exibir": "Portas Abertas",
            })
        except Exception as e:
            log("Erro lendo artigo Portas Abertas:", e)
    itens.sort(key=lambda i: i["quando"], reverse=True)
    return itens


# ---------------------------------------------------------------- filtro e classificação

PROPAGANDA = [
    "inscri", "matrícula", "matricula", "curso", "bônus", "bonus", "cupom", "desconto",
    "participe", "jantar", "ingresso", "vagas", "link na bio", "compre", "promoção",
    "mentoria", "palestra", "aula ao vivo", "garanta", "forms.gle", "docs.google.com/forms",
    "hotmart", "kiwify", "previsões para", "assine", "patrocin",
]
ESPORTE = ["fórmula 1", "formula 1", " f1 ", "fia ", "futebol", "campeonato", "gol ", "copa do",
           "brasileirão", "libertadores", "nba", "ufc", "tênis", "hóquei", "olimpíada", "esporte"]
TECNO = ["inteligência artificial", " ia ", "i.a.", "hacker", "ciber", "iphone", "apple", "google",
         "microsoft", "openai", "chatgpt", "telegram", "durov", "whatsapp", "meta ", "chip",
         "semicondutor", "data center", "robô", "satélite", "tecnologia", "app ", "aplicativo",
         "nvidia", "tesla", "musk", "x.com", "algoritmo", "dados", "internet", "5g", "cripto",
         "bitcoin", "drex", "moeda digital", "biometria", "reconhecimento facial", "spacex"]
BRASIL = ["lula", "bolsonaro", "stf", "congresso", "senado", "câmara", "planalto", "pf ",
          "polícia federal", "governo federal", "ministro do stf", "governo lula", "alcolumbre", "motta",
          "moraes", "gilmar", "pl ", "pt ", "tse", "brasília", "petrobras", "sus", "inss",
          "pé-de-meia", "valdemar", "tarcísio", "vorcaro", "estatais"]
IMPACTO = ["guerra", "ataque", "míssil", "missil", "bombardeio", "mortos", "morte", "prende",
           "preso", "prisão", "stf", "eleição", "eleições", "presidente", "sanção", "sanções",
           "crise", "explosão", "terremoto", "golpe", "renúncia", "invasão", "nuclear", "otan",
           "israel", "irã", "ira ", "china", "rússia", "ucrânia", "trump", "putin", "urgente",
           "hackers", "derruba", "colapso", "indulto", "impeachment", "perseguição"]


def eh_lixo(item):
    t = " " + item["bruto"].lower() + " "
    if len(item["texto"]) < 25:
        return True
    if any(p in t for p in PROPAGANDA):
        return True
    if any("forms" in l or "hotmart" in l for l in item["links"]):
        return True
    if any(re.search(r"(?<!\w)" + re.escape(e.strip()) + r"(?!\w)", t) for e in ESPORTE):
        return True
    return False


def classificar_simples(item):
    t = " " + item["texto"].lower() + " "
    bandeira_br = "🇧🇷" in item["bruto"]
    if item.get("categoria_fixa"):
        cat = item["categoria_fixa"]
    elif any(k in t for k in TECNO):
        cat = "tecnologia"
    elif bandeira_br or any(k in t for k in BRASIL):
        cat = "politica"
    else:
        cat = "geopolitica"
    impacto = min(10, 3 + 2 * sum(1 for k in IMPACTO if k in t))
    linhas = [l.strip() for l in item["texto"].split("\n") if l.strip()]
    titulo = linhas[0] if linhas else item["texto"]
    fonte = ""
    m = re.search(r"\s[-–—]\s([A-ZÀ-Ú][\w\s\.]{1,25})$", titulo)
    if m:
        fonte = m.group(1).strip()
        titulo = titulo[: m.start()].strip()
    # no modo simples não copiamos o texto das matérias dos sites (só a manchete)
    resumo = "" if item["origem"].startswith("rss") or item["origem"] in ("portas", "profecia", "mercado") else " ".join(linhas[1:])[:220]
    if item["origem"] in ("rss", "portas"):
        fonte = item["canal"].replace("noticias.", "")
    return {"categoria": cat, "impacto": impacto, "titulo": titulo, "resumo": resumo, "fonte": fonte}


def classificar_gemini(item):
    prompt = f"""Você edita notícias para o Instagram cristão "{CFG['marca'].title()}".
Leia a notícia abaixo e responda SÓ um JSON com:
- "categoria": "geopolitica" (mundo, guerras, economia mundial), "tecnologia" (IA, hackers, apps, big techs),
  "politica" (política do Brasil), "cristao" (igreja, cristãos, perseguição, Israel com viés religioso),
  "profecia" (sinais dos tempos, profecia bíblica, volta de Cristo, arrebatamento, fim dos tempos),
  "mercado" (grandes notícias do mercado financeiro: bolsas, dólar, juros, petróleo, economia dos EUA, China, Brasil, Europa, Rússia;
  notícia de uma empresa pequena, promoção de produto ou dica de investimento = "descartar")
  ou "descartar" (propaganda, esporte, fofoca, curso, evento pago, assunto sem importância)
- "impacto": 0 a 10 (10 = guerra, ataque, decisão histórica; 2 = curiosidade)
- IMPORTANTE: escreva título e resumo SEMPRE em português do Brasil, com acentos corretos. Se a notícia estiver em inglês ou outro idioma, TRADUZA.
- "titulo": manchete REESCRITA com suas palavras, em português, máx 90 caracteres, sem emoji, informativa e neutra
- "resumo": 1 ou 2 frases REESCRITAS explicando o fato e por que importa, máx 220 caracteres. Não invente nada que não esteja no texto.
- "fonte": veículo citado no texto (ex.: "Folha", "Reuters") ou "" se não houver
- "foto": 2 ou 3 palavras EM INGLÊS para buscar uma foto séria e neutra num banco de imagens.
  Prefira a BANDEIRA do país envolvido ou a VISTA da cidade/prédio oficial (ex.: "Lebanon flag", "Beirut city",
  "Brazil congress Brasilia", "Germany flag", "judge gavel", "stock market screen", "church interior").
  NUNCA nome de pessoa. NUNCA palavras como war, attack, conflict, explosion, crime, fire, celebration.
  Para notícia do Brasil, use algo como "Brazil national congress Brasilia", "Brazil supreme court building" ou "Brazil flag".
- "pais": nome EM INGLÊS do país principal da notícia (ex.: "Brazil", "United States", "North Korea", "Paraguay") ou "" se não houver
Notícia:
\"\"\"{item['texto'][:1500]}\"\"\""""
    ultimo = None
    r = None
    tentativas = [
        ("gemini-2.5-flash", {"thinkingConfig": {"thinkingBudget": 0}}),
        ("gemini-2.0-flash", {}),
        ("gemini-2.5-flash-lite", {"thinkingConfig": {"thinkingBudget": 0}}),
        ("gemini-flash-lite-latest", {}),
        ("gemini-flash-latest", {}),
    ]
    erros = []
    for modelo, extra in tentativas:
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4, **extra}}
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_KEY}"
        try:
            r = requests.post(url, json=body, timeout=30)
        except Exception as e:
            erros.append(f"{modelo}: {e.__class__.__name__}")
            continue
        if r.status_code == 200:
            break
        erros.append(f"{modelo}: {r.status_code} {r.text[:100]}")
    else:
        raise RuntimeError(" | ".join(erros))
    txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    d = json.loads(txt)
    if item.get("categoria_fixa") and d.get("categoria") != "descartar":
        d["categoria"] = item["categoria_fixa"]
    if d.get("categoria") != "descartar" and sem_acento(d.get("titulo", "") + " " + d.get("resumo", "")):
        d = corrigir_acentos(d)
    return d


def sem_acento(t):
    """True quando um texto em português veio sem nenhum acento (o Gemini às vezes faz isso)."""
    if len(t) < 40 or re.search(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]", t):
        return False
    return bool(re.search(r"\b(nao|sao|ja|apos|tambem|ate|esta|pais|paises|alem)\b|coes\b|cao\b|oes\b", t, re.I))


def corrigir_acentos(d):
    """Pede ao Gemini só para acentuar o título e o resumo; se falhar, devolve como estava."""
    prompt = ("Corrija SÓ a acentuação deste texto em português do Brasil (á, ã, ç, é, ê, í, ó, õ, ú), sem mudar as palavras. "
              'Responda só um JSON {"titulo": "...", "resumo": "..."}.\n\n'
              + json.dumps({"titulo": d.get("titulo", ""), "resumo": d.get("resumo", "")}, ensure_ascii=False))
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
    for modelo in ["gemini-2.0-flash", "gemini-flash-lite-latest", "gemini-2.5-flash"]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_KEY}"
            r = requests.post(url, json=body, timeout=30)
            if r.status_code != 200:
                continue
            c = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            if c.get("titulo") and not sem_acento(c["titulo"] + " " + c.get("resumo", "")):
                log("Acentos corrigidos:", c["titulo"])
                d["titulo"], d["resumo"] = c["titulo"], c.get("resumo", d.get("resumo", ""))
                return d
        except Exception:
            continue
    log("Não consegui corrigir os acentos:", d.get("titulo"))
    return d


def classificar(item):
    if GEMINI_KEY:
        try:
            return classificar_gemini(item)
        except Exception as e:
            log("Gemini falhou, usando modo simples:", e)
    return classificar_simples(item)


# ---------------------------------------------------------------- card

def fonte(tam, peso="ExtraBold"):
    f = ImageFont.truetype(FONT, tam)
    try:
        f.set_variation_by_name(peso)
    except Exception:
        pass
    return f


def quebrar(draw, texto, f, largura):
    linhas, atual = [], ""
    for p in texto.split():
        teste = (atual + " " + p).strip()
        if draw.textlength(teste, font=f) <= largura:
            atual = teste
        else:
            if atual:
                linhas.append(atual)
            atual = p
    if atual:
        linhas.append(atual)
    return linhas


def caber(draw, texto, largura, max_linhas, tam_max, tam_min, peso="ExtraBold"):
    for tam in range(tam_max, tam_min - 1, -4):
        f = fonte(tam, peso)
        ls = quebrar(draw, texto, f, largura)
        cabe = all(draw.textlength(l, font=f) <= largura for l in ls)
        if len(ls) <= max_linhas and cabe:
            return f, ls, tam
    f = fonte(tam_min, peso)
    ls = quebrar(draw, texto, f, largura)[:max_linhas]
    ls[-1] = ls[-1].rstrip(".,;") + "…"
    return f, ls, tam_min


def _glow(img, xy, raio, cor, forca=1.0):
    """Mancha de luz desfocada (efeito neon)."""
    W, H = img.size
    camada = Image.new("RGB", (W, H), (0, 0, 0))
    dd = ImageDraw.Draw(camada)
    x, y = xy
    dd.ellipse([x - raio, y - raio, x + raio, y + raio], fill=tuple(int(c * forca) for c in cor))
    camada = camada.filter(ImageFilter.GaussianBlur(raio * 0.55))
    return ImageChops.add(img, camada)


def _texto_glow(img, xy, texto, f, cor, blur=10):
    W, H = img.size
    cam = Image.new("RGB", (W, H), (0, 0, 0))
    ImageDraw.Draw(cam).text(xy, texto, font=f, fill=cor)
    img = ImageChops.add(img, cam.filter(ImageFilter.GaussianBlur(blur)))
    ImageDraw.Draw(img).text(xy, texto, font=f, fill=(255, 255, 255))
    return img


def gerar_card(n, formato, destino):
    W, H = (1080, 1920) if formato == "story" else (1080, 1350)
    story = formato == "story"
    cat = CATS[n["categoria"]]
    cor = cat["cor"]
    ciano = (0, 200, 255)
    # 1) fundo escuro com luzes neon
    img = Image.new("RGB", (W, H), (4, 6, 14))
    img = _glow(img, (int(W * 0.95), int(H * 0.12)), 520, cor, 0.85)
    img = _glow(img, (int(W * 0.0), int(H * 0.78)), 480, ciano if n["categoria"] != "tecnologia" else (255, 0, 140), 0.45)
    img = _glow(img, (int(W * 0.5), int(H * 1.05)), 420, cor, 0.5)
    d = ImageDraw.Draw(img, "RGBA")
    # 2) grade em perspectiva (chão futurista)
    hz = int(H * (0.80 if story else 0.82))
    for i in range(-14, 15):
        d.line([(W / 2 + i * 22, hz), (W / 2 + i * 260, H)], fill=(*cor, 38), width=2)
    yy, passo = hz, 8
    while yy < H:
        d.line([(0, yy), (W, yy)], fill=(*cor, 34), width=2)
        passo *= 1.35
        yy += int(passo)
    # pontinhos de "dados"
    import random
    rnd = random.Random(n["titulo"])
    for _ in range(140):
        x, y = rnd.randint(0, W), rnd.randint(0, hz)
        d.ellipse([x, y, x + 3, y + 3], fill=(255, 255, 255, rnd.randint(25, 90)))
    # 3) moldura HUD nos cantos
    M = 60
    L = 90
    for (cx, cy, sx, sy) in [(M, M, 1, 1), (W - M, M, -1, 1), (M, H - M, 1, -1), (W - M, H - M, -1, -1)]:
        d.line([(cx, cy), (cx + sx * L, cy)], fill=(*cor, 230), width=5)
        d.line([(cx, cy), (cx, cy + sy * L)], fill=(*cor, 230), width=5)
    # 4) topo: marca
    topo = 150 if story else 105
    MX = 100
    fm = fonte(46, "Black")
    img = _texto_glow(img, (MX, topo), CFG["marca"], fm, cor, 14)
    d = ImageDraw.Draw(img, "RGBA")
    # selo do assunto (contorno neon)
    fs = fonte(32, "Bold")
    rotulo = cat["nome"]
    if n.get("impacto", 0) >= 7:
        rotulo = "URGENTE • " + rotulo
    ws = d.textlength(rotulo, font=fs)
    y0 = topo + 100
    d.rounded_rectangle([MX, y0, MX + ws + 60, y0 + 64], radius=12, fill=(*cor, 60), outline=(*cor, 255), width=3)
    d.text((MX + 30, y0 + 14), rotulo, font=fs, fill=(255, 255, 255))
    # 5) painel de vidro com a manchete
    rod = H - (250 if story else 215)
    larg = W - 2 * MX - 60
    max_l = 8 if story else 6
    ft, ls, tam = caber(d, n["titulo"].upper(), larg, max_l, 92 if story else 76, 44, "Black")
    lh = int(tam * 1.14)
    alt_t = len(ls) * lh
    lr, tr, fr = [], 0, None
    if n.get("resumo"):
        fr, lr, tr = caber(d, n["resumo"], larg, 5 if story else 3, 42, 30, "Medium")
    alt_r = (36 + len(lr) * int(tr * 1.35)) if lr else 0
    pad = 50
    painel_h = alt_t + alt_r + 2 * pad + 20
    area_ini, area_fim = y0 + 110, rod - 40
    py = area_ini + max(0, (area_fim - area_ini - painel_h) // 2)
    vidro = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dv = ImageDraw.Draw(vidro)
    dv.rounded_rectangle([MX - 20, py, W - MX + 20, py + painel_h], radius=36, fill=(255, 255, 255, 22), outline=(255, 255, 255, 70), width=2)
    img = Image.alpha_composite(img.convert("RGBA"), vidro).convert("RGB")
    d = ImageDraw.Draw(img, "RGBA")
    # barra neon à esquerda do painel
    d.rounded_rectangle([MX - 20, py + 40, MX - 12, py + painel_h - 40], radius=4, fill=(*cor, 255))
    y = py + pad
    for k, l in enumerate(ls):
        if k == 0:
            img = _texto_glow(img, (MX + 30, y), l, ft, cor, 12)
            d = ImageDraw.Draw(img, "RGBA")
        else:
            d.text((MX + 30, y), l, font=ft, fill=(255, 255, 255))
        y += lh
    if lr:
        y += 36
        for l in lr:
            d.text((MX + 30, y), l, font=fr, fill=(200, 210, 230))
            y += int(tr * 1.35)
    if n.get("fonte_exibir"):
        ff = fonte(30, "SemiBold")
        txt = "Fonte: " + n["fonte_exibir"]
        d.text((W - MX - d.textlength(txt, font=ff), py + painel_h + 18), txt, font=ff, fill=(200, 210, 230))
    # 6) rodapé: faixa de assuntos + data + @
    fy = rod + 40
    d.rectangle([0, fy, W, fy + 64], fill=(*cor, 200))
    fx = fonte(28, "Bold")
    faixa = "  ◆  ".join(CFG.get("faixa", ["GEOPOLÍTICA", "TECNOLOGIA", "POLÍTICA", "MUNDO CRISTÃO"]) * 3)
    d.text((-40, fy + 16), faixa, font=fx, fill=(255, 255, 255))
    agora = datetime.now(TZ).strftime("%d.%m.%Y  •  %H:%M")
    fd = fonte(30, "SemiBold")
    d.text((MX, fy + (100 if story else 84)), agora, font=fd, fill=(190, 200, 220))
    arroba = CFG.get("arroba", "@ospentecasoficial")
    d.text((W - MX - d.textlength(arroba, font=fd), fy + (100 if story else 84)), arroba, font=fd, fill=(190, 200, 220))
    img.save(destino, "JPEG", quality=92)
    return destino


# ---------------------------------------------------------------- card com foto (estilo CNN)

VERMELHO = (220, 30, 45)


def _cover(img, W, H):
    return ImageOps.fit(img.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, 0.4))


def _degrade(W, H, inicio, forca=245):
    """Escurecido de baixo para cima (começa em `inicio` da altura)."""
    g = Image.new("L", (1, H), 0)
    for y in range(H):
        t = max(0.0, (y / H - inicio) / (1 - inicio))
        g.putpixel((0, y), int(forca * min(1, t ** 0.9)))
    return g.resize((W, H))


def gerar_card_foto(n, formato, foto, destino):
    W, H = (1080, 1920) if formato == "story" else (1080, 1350)
    story = formato == "story"
    cat = CATS[n["categoria"]]
    cor = cat["cor"]

    base = _cover(Image.open(foto), W, H)
    # leve escurecida geral + escurecido forte embaixo + um pouco no topo
    base = Image.blend(base, Image.new("RGB", (W, H), (0, 0, 0)), 0.18 if story else 0.28)
    preto = Image.new("RGB", (W, H), (5, 7, 12))
    base = Image.composite(preto, base, _degrade(W, H, 0.38 if story else 0.18, 245 if story else 250))
    topo = Image.new("L", (1, H), 0)
    for y in range(int(H * 0.18)):
        topo.putpixel((0, y), int(170 * (1 - y / (H * 0.18))))
    base = Image.composite(preto, base, topo.resize((W, H)))
    d = ImageDraw.Draw(base, "RGBA")

    M = 70
    # ---- topo: marca
    ty = 120 if story else 60
    fm = fonte(40, "Black")
    base = _texto_glow(base, (M, ty), CFG["marca"], fm, cor, 10)
    d = ImageDraw.Draw(base, "RGBA")
    d.rectangle([M, ty + 56, M + 90, ty + 62], fill=VERMELHO)

    # ---- bloco de baixo (de baixo para cima)
    larg = W - 2 * M
    rodape_h = 150 if story else 120
    y_fim = H - rodape_h - (60 if story else 30)

    ft, ls, tam = caber(d, n["titulo"], larg, 5 if story else 4, 82 if story else 70, 46, "ExtraBold")
    lh = int(tam * 1.16)
    lr, tr, fr = [], 0, None
    if n.get("resumo"):
        fr, lr, tr = caber(d, n["resumo"], larg, 3, 40, 30, "Medium")
    alt_r = (24 + len(lr) * int(tr * 1.35)) if lr else 0
    fonte_h = 52 if n.get("fonte_exibir") else 0
    y = y_fim - fonte_h - alt_r - len(ls) * lh

    # selo
    fs = fonte(34, "Bold")
    urgente = n.get("impacto", 0) >= 7
    rotulo = "URGENTE" if urgente else cat["nome"]
    ws = d.textlength(rotulo, font=fs)
    sy = y - 92
    d.rounded_rectangle([M, sy, M + ws + 56, sy + 64], radius=32, fill=VERMELHO if urgente else cor)
    d.text((M + 28, sy + 13), rotulo, font=fs, fill=(255, 255, 255))

    # sombra suave atrás da manchete e do resumo (legibilidade em fotos agitadas)
    sombra = Image.new("L", (W, H), 0)
    ds = ImageDraw.Draw(sombra)
    yy = y
    for l in ls:
        ds.text((M, yy), l, font=ft, fill=255); yy += lh
    if lr:
        yy += 24
        for l in lr:
            ds.text((M, yy), l, font=fr, fill=255); yy += int(tr * 1.35)
    sombra = sombra.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(18))
    base = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), base, sombra.point(lambda v: int(v * 0.75)))
    d = ImageDraw.Draw(base, "RGBA")
    # manchete
    for l in ls:
        d.text((M, y), l, font=ft, fill=(255, 255, 255))
        y += lh
    # resumo
    if lr:
        y += 24
        for l in lr:
            d.text((M, y), l, font=fr, fill=(215, 222, 235))
            y += int(tr * 1.35)
    # fonte
    if n.get("fonte_exibir"):
        ff = fonte(30, "SemiBold")
        d.text((M, y + 16), "Fonte: " + n["fonte_exibir"], font=ff, fill=(175, 185, 205))

    # ---- rodapé: botão "siga" + data
    by = H - rodape_h
    fb = fonte(36, "Bold")
    txt = "SIGA " + CFG.get("arroba", "@ospentecasoficial").upper()
    wb = d.textlength(txt, font=fb)
    d.rounded_rectangle([M, by, M + wb + 70, by + 84], radius=26, fill=(255, 255, 255))
    d.text((M + 35, by + 22), txt, font=fb, fill=(15, 18, 28))
    fd = fonte(28, "SemiBold")
    data = datetime.now(TZ).strftime("%d.%m.%Y")
    d.text((W - M - d.textlength(data, font=fd), by + 28), data, font=fd, fill=(170, 180, 200))

    base.save(destino, "JPEG", quality=92)
    return destino



def _limpar_chave_pixabay(bruto):
    """Aceita a chave pura ou colada com espaços, quebra de linha ou dentro do link."""
    m = re.search(r"\d{5,}-[0-9a-fA-F]{20,}", bruto or "")
    return m.group(0) if m else (bruto or "").strip()


PIXABAY_KEY = _limpar_chave_pixabay(os.getenv("PIXABAY_API_KEY", ""))
FOTO_PADRAO = {
    "geopolitica": "world map globe",
    "politica": "Brasilia Brazil congress",
    "tecnologia": "technology circuit",
    "cristao": "church cross",
}


def candidatas_pixabay(termo, formato, st):
    """Até 6 fotos do Pixabay para o termo (busca guardada por 24 h), sem as já usadas."""
    if not PIXABAY_KEY or not termo:
        return []
    try:
        cache = st.setdefault("cache_fotos", {})
        chave = f"{termo}|{formato}"
        hits = cache.get(chave, {}).get("hits")
        if not hits or time.time() - cache[chave]["quando"] > 23 * 3600:
            r = requests.get("https://pixabay.com/api/", params={
                "key": PIXABAY_KEY, "q": termo[:100], "image_type": "photo", "safesearch": "true",
                "orientation": "vertical" if formato == "story" else "all", "per_page": 60,
                "min_width": 900}, timeout=30)
            if r.status_code != 200 or not r.text.lstrip().startswith("{"):
                log(f"Pixabay respondeu {r.status_code}: {r.text[:120]}")
                return []
            palavras_busca = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", termo)]
            proibidas = ("firework", "pyrotechnic", "party", "celebrat", "new year", "wedding", "christmas",
                         "birthday", "carnival", "festival", "sylvester", "explosion", "blood", "weapon", "gun",
                         "woman", "man", "girl", "boy", "model", "portrait", "people", "person", "child",
                         "cat", "dog", "kitten", "puppy", "animal", "beach", "dune", "sand", "palm", "ferris")
            hits = []
            for h in r.json().get("hits", []):
                tags = h.get("tags", "").lower()
                palavras_tag = re.findall(r"[a-z]+", tags)
                ruim = any((" " in x and x in tags) or any(t == x or (len(x) > 5 and t.startswith(x)) for t in palavras_tag)
                           for x in proibidas)
                if ruim:
                    continue
                if palavras_busca and not any(any(t.startswith(w[:5]) for t in palavras_tag) for w in palavras_busca):
                    continue
                hits.append({"id": h["id"], "url": h["largeImageURL"], "prev": h.get("webformatURL", "")})
            cache[chave] = {"quando": time.time(), "hits": hits[:15]}
        usadas = set(st.setdefault("fotos_usadas", []))
        return [h for h in hits if str(h["id"]) not in usadas][:6]
    except Exception as e:
        log("Pixabay falhou:", e)
        return []


def gemini_escolhe_foto(n, cands):
    """Mostra as fotos ao Gemini junto com a manchete; ele devolve a que combina (ou nenhuma)."""
    import base64
    imgs = []
    for c in cands:
        try:
            r = requests.get(c.get("prev") or c["url"], timeout=30)
            if r.status_code == 200:
                imgs.append((c, base64.b64encode(r.content).decode()))
        except Exception:
            pass
    if not imgs:
        return None
    texto = (f"Manchete de notícia: \"{n['titulo']}\"\n"
             f"Abaixo estão {len(imgs)} fotos numeradas de 1 a {len(imgs)}, na ordem.\n"
             "Escolha a foto que melhor ilustra essa notícia de forma séria e CORRETA: o país, a cidade, o prédio "
             "ou o tema certo (ex.: notícia do Brasil precisa de algo do Brasil; Coreia do Norte não é Coreia do Sul; "
             "STF/Senado do Brasil não é o Capitólio dos EUA). Responda 0 se nenhuma combinar. "
             "Nunca escolha animais, praias, paisagens genéricas, festas, comida ou pessoas comuns. "
             'Responda só um JSON: {"escolha": numero}')
    partes = [{"text": texto}] + [{"inline_data": {"mime_type": "image/jpeg", "data": b}} for _, b in imgs]
    body = {"contents": [{"parts": partes}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0,
                                 "thinkingConfig": {"thinkingBudget": 0}}}
    erros = []
    for modelo in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-lite-latest", "gemini-flash-latest"]:
        b = dict(body)
        if not modelo.startswith("gemini-2.5"):
            b["generationConfig"] = {"responseMimeType": "application/json", "temperature": 0}
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_KEY}"
        try:
            r = requests.post(url, json=b, timeout=45)
            if r.status_code != 200:
                erros.append(f"{modelo}: {r.status_code} {r.text[:120]}")
                continue
            d = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            k = int(d.get("escolha", 0))
            return imgs[k - 1][0] if 1 <= k <= len(imgs) else None
        except Exception as e:
            erros.append(f"{modelo}: {e.__class__.__name__}")
    log("Gemini não conseguiu escolher a foto:", " | ".join(erros))
    return "ERRO"


def _baixar_foto(escolhida, termo, st):
    try:
        destino = CARDS / f"_foto_{escolhida['id']}.jpg"
        destino.write_bytes(requests.get(escolhida["url"], timeout=60).content)
        st["fotos_usadas"] = (st.setdefault("fotos_usadas", []) + [str(escolhida["id"])])[-300:]
        log(f"Foto escolhida para '{termo}': {escolhida['id']}")
        return destino
    except Exception as e:
        log("Erro baixando foto:", e)
        return None


def buscar_foto(n, formato, st):
    """Sempre tenta sair com foto da web (Pixabay).
    1) termo da notícia, conferido pelo Gemini; 2) bandeira do país; 3) se o Gemini estiver fora do ar,
    usa a bandeira do país ou a primeira foto filtrada; 4) por último, uma foto séria da categoria."""
    termos = []
    if n.get("foto"):
        termos.append(n["foto"])
    if n.get("pais"):
        termos.append(f"{n['pais']} flag")
    padrao = FOTO_PADRAO.get(n["categoria"])
    if padrao and padrao not in termos:
        termos.append(padrao)
    reserva = None  # melhor foto sem conferência, caso o Gemini falhe
    for termo in termos:
        cands = candidatas_pixabay(termo, formato, st)
        if not cands:
            continue
        if not GEMINI_KEY:
            return _baixar_foto(cands[0], termo, st)
        escolhida = gemini_escolhe_foto(n, cands)
        if escolhida == "ERRO":
            # Gemini fora do ar: guarda a 1ª candidata (bandeira tem prioridade) e segue sem gastar mais chamadas
            if reserva is None or termo.endswith(" flag"):
                reserva = (cands[0], termo)
            if termo.endswith(" flag"):
                break
            continue
        if escolhida:
            return _baixar_foto(escolhida, termo, st)
        log(f"Nenhuma foto combinou para '{termo}'")
    if reserva:
        log("Usando foto sem conferência do Gemini")
        return _baixar_foto(reserva[0], reserva[1], st)
    # último recurso: foto séria da categoria, sem conferência
    if padrao:
        cands = candidatas_pixabay(padrao, formato, st)
        if cands:
            return _baixar_foto(cands[0], padrao, st)
    return None

# ---------------------------------------------------------------- card preto (preto, branco e vermelho)

PRETO = (0, 0, 0)
BRANCO = (255, 255, 255)
VERMELHO_FORTE = (220, 0, 0)


def gerar_card_preto(n, formato, destino):
    W, H = (1080, 1920) if formato == "story" else (1080, 1350)
    story = formato == "story"
    cat = CATS[n["categoria"]]
    img = Image.new("RGB", (W, H), PRETO)
    d = ImageDraw.Draw(img)
    M = 80
    larg = W - 2 * M

    # topo: marca em branco + traço vermelho
    ty = 150 if story else 70
    fm = fonte(42, "Black")
    d.text((M, ty), CFG["marca"], font=fm, fill=BRANCO)
    d.rectangle([M, ty + 62, M + 110, ty + 70], fill=VERMELHO_FORTE)
    fd = fonte(30, "SemiBold")
    data = datetime.now(TZ).strftime("%d.%m.%Y")
    d.text((W - M - d.textlength(data, font=fd), ty + 8), data, font=fd, fill=BRANCO)

    # medidas do bloco central
    ft, ls, tam = caber(d, n["titulo"], larg - 40, 6 if story else 5, 92 if story else 78, 50, "ExtraBold")
    lh = int(tam * 1.16)
    lr, tr, fr = [], 0, None
    if n.get("resumo"):
        fr, lr, tr = caber(d, n["resumo"], larg - 40, 4 if story else 3, 42, 32, "Medium")
    alt_t = len(ls) * lh
    alt_r = ((40 + len(lr) * int(tr * 1.38)) if lr else 0) + (70 if n.get("fonte_exibir") else 0)
    alt = 64 + 50 + alt_t + alt_r
    topo_util, base_util = ty + 110, H - (230 if story else 170)
    y = topo_util + max(0, (base_util - topo_util - alt) // 2)

    # selo vermelho
    fs = fonte(34, "Black")
    rotulo = "URGENTE" if n.get("impacto", 0) >= 7 else cat["nome"]
    ws = d.textlength(rotulo, font=fs)
    d.rectangle([M, y, M + ws + 48, y + 64], fill=VERMELHO_FORTE)
    d.text((M + 24, y + 12), rotulo, font=fs, fill=BRANCO)
    y += 64 + 50

    # barra vermelha à esquerda da manchete
    d.rectangle([M, y + 6, M + 12, y + alt_t - int(tam * 0.2)], fill=VERMELHO_FORTE)
    for l in ls:
        d.text((M + 40, y), l, font=ft, fill=BRANCO)
        y += lh
    if lr:
        y += 40
        for l in lr:
            d.text((M + 40, y), l, font=fr, fill=BRANCO)
            y += int(tr * 1.38)
    if n.get("fonte_exibir"):
        ff = fonte(30, "SemiBold")
        d.text((M + 40, y + 28), "Fonte: " + n["fonte_exibir"], font=ff, fill=BRANCO)

    # rodapé: linha vermelha, siga e fonte
    by = H - (200 if story else 140)
    d.rectangle([M, by, W - M, by + 6], fill=VERMELHO_FORTE)
    fb = fonte(36, "Black")
    txt = "SIGA " + CFG.get("arroba", "@ospentecasoficial").upper()
    d.text((M, by + 34), txt, font=fb, fill=BRANCO)

    img.save(destino, "JPEG", quality=95)
    return destino


def montar_card(n, formato, destino, st):
    """Card só de texto: fundo preto, letra branca e detalhes vermelhos (sem foto)."""
    return gerar_card_preto(n, formato, destino)


def montar_card_com_foto(n, formato, destino, st):
    """Tenta o card com foto; se não der, usa o card neon."""
    foto = buscar_foto(n, formato, st)
    if foto:
        try:
            gerar_card_foto(n, formato, foto, destino)
            foto.unlink(missing_ok=True)
            return destino
        except Exception as e:
            log("Card com foto falhou:", e)
    return gerar_card(n, formato, destino)


# ---------------------------------------------------------------- instagram

def ig(metodo, caminho, **params):
    params["access_token"] = TOKEN
    url = f"{GRAPH}/{caminho}"
    r = requests.request(metodo, url, params=params if metodo == "GET" else None,
                         data=params if metodo != "GET" else None, timeout=60)
    d = r.json()
    if "error" in d:
        raise RuntimeError(f"Instagram: {d['error'].get('message')}")
    return d


def uso_do_dia():
    try:
        d = ig("GET", f"{IG_ID}/content_publishing_limit", fields="quota_usage,config")
        return d["data"][0].get("quota_usage", 0)
    except Exception as e:
        log("Não consegui ler o limite:", e)
        return 0


def publicar(img_url, formato, legenda=""):
    p = {"image_url": img_url}
    if formato == "story":
        p["media_type"] = "STORIES"
    else:
        p["caption"] = legenda
    cid = ig("POST", f"{IG_ID}/media", **p)["id"]
    for _ in range(20):
        st = ig("GET", cid, fields="status_code").get("status_code")
        if st == "FINISHED":
            break
        if st == "ERROR":
            raise RuntimeError("Instagram recusou a imagem")
        time.sleep(4)
    return ig("POST", f"{IG_ID}/media_publish", creation_id=cid)["id"]


def git_sincronizar():
    """Desfaz qualquer rebase pela metade e traz o que estiver no GitHub,
    mantendo as nossas mudanças quando houver conflito no estado.json."""
    subprocess.run(["git", "rebase", "--abort"], capture_output=True)
    subprocess.run(["git", "merge", "--abort"], capture_output=True)
    subprocess.run(["git", "checkout", "-q", "main"], capture_output=True)
    subprocess.run(["git", "pull", "-q", "--rebase", "-X", "theirs", "origin", "main"], capture_output=True)


def git_enviar():
    """Envia os commits; se o GitHub tiver algo novo, sincroniza e tenta de novo."""
    for _ in range(4):
        if subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], capture_output=True).returncode == 0:
            return True
        git_sincronizar()
        time.sleep(3)
    return False


def subir_imagem(caminho):
    """Coloca a imagem no repositório e devolve o link público (raw do GitHub)."""
    repo = os.getenv("GITHUB_REPOSITORY")
    if not repo:
        raise RuntimeError("Fora do GitHub: sem como hospedar a imagem")
    subprocess.run(["git", "add", str(caminho)], check=True)
    subprocess.run(["git", "commit", "-q", "-m", f"card {caminho.name}"], check=True)
    if not git_enviar():
        raise RuntimeError("Não consegui enviar a imagem para o GitHub")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip()
    url = f"https://raw.githubusercontent.com/{repo}/{sha}/{caminho.relative_to(BASE).as_posix()}"
    for _ in range(10):  # espera o link ficar disponível
        if requests.head(url, timeout=20).status_code == 200:
            break
        time.sleep(3)
    return url


def limpar_cards_antigos():
    limite = time.time() - 3 * 86400
    for f in CARDS.glob("_foto_*.jpg"):
        f.unlink(missing_ok=True)
    for f in CARDS.glob("*.jpg"):
        if f.stat().st_mtime < limite:
            f.unlink()


# ---------------------------------------------------------------- escolha

def coletar():
    itens = []
    for c in CFG["canais_telegram"]:
        try:
            itens += ler_telegram(c)
        except Exception as e:
            log("Erro lendo Telegram", c, e)
    for u in CFG["rss_cristao"]:
        try:
            itens += ler_rss(u)
        except Exception as e:
            log("Erro lendo RSS", u, e)
    for f in CFG.get("rss_noticias", []):
        u = f["url"] if isinstance(f, dict) else f
        try:
            itens += ler_rss(u, cristao=False, fonte_exibir=(f.get("fonte", "") if isinstance(f, dict) else ""),
                              categoria=(f.get("categoria", "") if isinstance(f, dict) else ""))
        except Exception as e:
            log("Erro lendo RSS", u, e)
    itens += ler_profecia()
    itens += ler_mercado()
    agora = datetime.now(timezone.utc)
    def recente(i):
        horas = 48 if i["origem"] in ("rss", "rss_noticia", "profecia") else (24 if i["origem"] == "mercado" else 18)
        return i["quando"] >= agora - timedelta(hours=horas)
    return [i for i in itens if recente(i) and not eh_lixo(i)]


def candidatos(st, itens, categoria=None, origem=None):
    out = []
    for i in itens:
        if i["id"] in st["postados"]:
            continue
        if origem and i["origem"] != origem:
            continue
        if categoria == "cristao" and i["origem"] != "rss" and not i.get("categoria_fixa"):
            pass
        out.append(i)
    return out


def preparar(st, lista, categoria=None, max_tentativas=6):
    """Escolhe uma notícia válida e inédita. O filtro rápido roda em todas;
    o Gemini (se houver chave) só reescreve a escolhida, para gastar pouco."""
    tentativas = 0
    for i in lista:
        if tentativas >= max_tentativas:
            break
        n = classificar_simples(i)
        if categoria and n["categoria"] != categoria:
            continue
        tentativas += 1
        st["postados"][i["id"]] = time.time()  # não reprocessar
        if any(parecido(n["titulo"], t) for t in st["titulos"]):
            log("Repetida:", n["titulo"][:60])
            continue
        if GEMINI_KEY:
            try:
                g = classificar_gemini(i)
                if g.get("categoria") == "descartar":
                    log("Gemini descartou:", n["titulo"][:60])
                    continue
                if i.get("categoria_fixa") in ("profecia", "mercado"):
                    pass  # mantém SINAIS DOS TEMPOS / MERCADO FINANCEIRO
                elif g.get("categoria") in CATS and (not categoria or g["categoria"] == categoria):
                    n["categoria"] = g["categoria"]
                n["titulo"] = (g.get("titulo") or n["titulo"]).strip()
                n["resumo"] = (g.get("resumo") or "").strip()
                n["impacto"] = g.get("impacto", n["impacto"])
                n["foto"] = (g.get("foto") or "").strip()
                n["pais"] = (g.get("pais") or "").strip()
                if any(parecido(n["titulo"], t) for t in st["titulos"]):
                    continue
            except Exception as e:
                if i.get("traduzir"):
                    log("Gemini falhou e a notícia é em inglês; pulando para não postar em inglês:", e)
                    st["postados"].pop(i["id"], None)  # tenta de novo na próxima rodada
                    continue
                log("Gemini falhou, usando texto original:", e)
        elif i.get("traduzir"):
            continue  # sem Gemini não há tradução
        n["id"] = i["id"]
        n["fonte_exibir"] = i.get("fonte_exibir", "")
        return n
    return None


def legenda(n):
    tags = CFG["hashtags"].get(n["categoria"], "")
    partes = [n["titulo"]]
    if n.get("resumo"):
        partes += ["", n["resumo"]]
    if n.get("fonte_exibir"):
        partes += ["", f"Fonte: {n['fonte_exibir']}"]
    partes += ["", CFG.get("assinatura", "🙏 Acompanhe os sinais dos tempos com o Os Pentecas."), "", tags]
    return "\n".join(p for p in partes if p is not None).strip()


# ---------------------------------------------------------------- rodada

def intervalo_stories():
    """Segundos entre stories, para espalhar o limite do dia pela janela de horário dos stories."""
    ini, fim = CFG["stories_inicio_hora"], CFG["stories_fim_hora"]
    janela = ((fim - ini) % 24 or 24) + (0.5 if fim == 0 else 0)
    return (janela * 3600) / max(1, max_stories_hoje())


def max_stories_hoje():
    """Na primeira semana posta menos, para o Instagram se acostumar com a conta."""
    try:
        inicio = datetime.fromisoformat(CFG["data_inicio"]).date()
        if (datetime.now(TZ).date() - inicio).days < 7:
            return CFG["stories_primeira_semana"]
    except Exception:
        pass
    return CFG["max_stories_por_dia"]


def rodada(teste=False):
    st = carregar_estado()
    agora = datetime.now(TZ)
    hoje = agora.strftime("%Y-%m-%d")
    dia = st["dias"].setdefault(hoje, {"stories": 0, "feed": 0})
    CARDS.mkdir(exist_ok=True)
    itens = coletar()
    itens.sort(key=lambda i: i["quando"], reverse=True)  # mais recentes primeiro
    log(f"{len(itens)} notícias válidas encontradas")

    if teste:
        pasta = CARDS / "teste"
        pasta.mkdir(exist_ok=True)
        feitos = 0
        for i in itens[:8]:
            n = classificar(i)
            if n.get("categoria") not in CATS:
                continue
            n["canal_nome"] = "Prof. Danuzio Neto" if i["canal"] == "profdanuzioneto" else i["canal"]
            gerar_card(n, "story", pasta / f"story_{feitos}.jpg")
            gerar_card(n, "feed", pasta / f"feed_{feitos}.jpg")
            log(n["categoria"], n["impacto"], "|", n["titulo"])
            feitos += 1
        return

    if not TOKEN:
        sys.exit("Falta a chave IG_TOKEN")
    usados = uso_do_dia()
    log(f"Postagens nas últimas 24h: {usados}")
    limite = CFG["limite_seguro_por_dia"]

    # ---- FEED (se for um dos horários e ainda não postou nesta hora)
    chave_hora = agora.strftime("%Y-%m-%d-%H")
    cat_feed = CFG["feed_horarios"].get(str(agora.hour))
    if cat_feed and chave_hora not in st["feed_horas"] and usados < limite:
        lista = candidatos(st, itens)
        lista = [i for i in lista if (i["origem"] == "rss") == (cat_feed == "cristao")]
        # prioridade: notícias com mais palavras de impacto
        lista.sort(key=lambda i: classificar_simples(i)["impacto"], reverse=True)
        n = preparar(st, lista, categoria=cat_feed, max_tentativas=10)
        if n:
            caminho = CARDS / f"feed_{agora:%Y%m%d_%H%M}.jpg"
            montar_card(n, "feed", caminho, st)
            try:
                url = subir_imagem(caminho)
                pid = publicar(url, "feed", legenda(n))
                log("FEED publicado:", pid, n["titulo"])
                st["titulos"].append(n["titulo"])
                st["feed_horas"].append(chave_hora)
                dia["feed"] += 1
                usados += 1
            except Exception as e:
                log("Erro no feed:", e)
                st["postados"].pop(n["id"], None)
        else:
            log("Sem notícia de", cat_feed, "para o feed agora")

    # ---- PORTAS ABERTAS: 1 story e 1 feed por dia, com fonte
    pa = CFG.get("portas_abertas", {})
    for tipo, hora in (("story", pa.get("hora_story", 14)), ("feed", pa.get("hora_feed", 16))):
        chave = f"pa_{tipo}"
        if agora.hour >= hora and st.get(chave) != hoje and usados < limite:
            try:
                lista = [i for i in ler_portas_abertas() if f"{i['id']}:{tipo}" not in st["postados"]]
            except Exception as e:
                log("Erro Portas Abertas:", e)
                lista = []
            if not lista:
                log("Portas Abertas: nada novo para", tipo)
                continue
            i = lista[0]
            n = classificar_simples(i)
            if GEMINI_KEY:
                try:
                    g = classificar_gemini(i)
                    n["titulo"] = (g.get("titulo") or n["titulo"]).strip()
                    n["resumo"] = (g.get("resumo") or "").strip()
                    n["impacto"] = g.get("impacto", n["impacto"])
                    n["foto"] = (g.get("foto") or "").strip()
                    n["pais"] = (g.get("pais") or "").strip()
                except Exception as e:
                    log("Gemini falhou (Portas Abertas):", e)
            n["categoria"] = "cristao"
            n["fonte_exibir"] = "Portas Abertas"
            caminho = CARDS / f"pa_{tipo}_{agora:%Y%m%d_%H%M}.jpg"
            montar_card(n, tipo, caminho, st)
            try:
                url = subir_imagem(caminho)
                pid = publicar(url, tipo, legenda(n))
                log(f"PORTAS ABERTAS {tipo} publicado:", pid, n["titulo"])
                st["postados"][f"{i['id']}:{tipo}"] = time.time()
                st[chave] = hoje
                usados += 1
            except Exception as e:
                log("Erro Portas Abertas", tipo, e)

    # ---- LIVRO: 1 story por dia com uma frase do livro O Anticristo (sem repetir)
    lv = CFG.get("livro")
    if lv and agora.hour >= lv.get("hora", 19) and st.get("livro_dia") != hoje and usados < limite:
        try:
            frases = json.loads((BASE / lv.get("arquivo", "frases_livro.json")).read_text(encoding="utf-8"))
            usadas = st.setdefault("livro_usadas", [])
            livres = [k for k in range(len(frases)) if k not in usadas]
            if not livres:
                usadas.clear()
                livres = list(range(len(frases)))
            k = random.choice(livres)
            n = {"titulo": "“" + frases[k] + "”", "categoria": "livro", "impacto": 0,
                 "resumo": lv.get("rodape", "Trecho do livro O Anticristo, de Tiago Nunes. Garanta o seu: link na bio.")}
            caminho = CARDS / f"livro_{agora:%Y%m%d_%H%M}.jpg"
            gerar_card_preto(n, "story", caminho)
            url = subir_imagem(caminho)
            pid = publicar(url, "story")
            log("LIVRO story publicado:", pid, frases[k][:60])
            usadas.append(k)
            st["livro_dia"] = hoje
            usados += 1
        except Exception as e:
            log("Erro no story do livro:", e)

    # ---- STORY
    h = agora.hour
    ini, fim = CFG["stories_inicio_hora"], CFG["stories_fim_hora"]
    if fim > ini:  # ex.: 7h às 20h no mesmo dia
        no_horario = ini <= h < fim
    else:  # passa da meia-noite (ex.: 6h às 0h)
        no_horario = h >= ini or h < fim or (fim == 0 and h == 0 and agora.minute < 45)
    if not no_horario:
        log("Fora do horário dos stories")
    elif dia["stories"] >= max_stories_hoje() or usados >= limite:
        log("Limite do dia atingido, sem story")
    elif time.time() - st.get("ultimo_story", 0) < intervalo_stories() - 120:
        log("Ainda cedo para o próximo story (espalhando ao longo do dia)")
    else:
        comuns = [i for i in candidatos(st, itens) if i["origem"] in ("telegram", "rss_noticia")]
        prof = [i for i in candidatos(st, itens) if i["origem"] == "profecia"]
        merc = [i for i in candidatos(st, itens) if i["origem"] == "mercado"]
        devidas = sum(1 for hh in CFG.get("mercado_horas", []) if h >= hh)
        n = None
        if merc and dia.get("mercado", 0) < devidas:
            n = preparar(st, merc)
            if n:
                n["_mercado"] = True
        if n:
            pass
        elif prof and not st.get("ultimo_foi_profecia"):
            n = preparar(st, prof) or preparar(st, comuns)
        else:
            n = preparar(st, comuns) or preparar(st, prof)
        if n:
            st["ultimo_foi_profecia"] = n["id"].startswith("prof:")
        if n:
            caminho = CARDS / f"story_{agora:%Y%m%d_%H%M}.jpg"
            montar_card(n, "story", caminho, st)
            try:
                url = subir_imagem(caminho)
                pid = publicar(url, "story")
                log("STORY publicado:", pid, n["titulo"])
                if n.get("_mercado"):
                    dia["mercado"] = dia.get("mercado", 0) + 1
                st["ultimo_story"] = time.time()
                st["titulos"].append(n["titulo"])
                dia["stories"] += 1
            except Exception as e:
                log("Erro no story:", e)
                st["postados"].pop(n["id"], None)
        else:
            log("Nenhuma notícia nova para story")

    limpar_cards_antigos()
    salvar_estado(st)


def salvar_no_git():
    try:
        subprocess.run(["git", "add", "-A", STATE_FILE.name, CARDS.name], check=False)
        r = subprocess.run(["git", "commit", "-q", "-m", "estado"], capture_output=True)
        if r.returncode == 0:
            git_enviar()
    except Exception as e:
        log("Erro salvando estado:", e)


def continuo(minutos):
    """Fica ligado por X minutos, fazendo uma rodada a cada meia hora (:00 e :30).
    O GitHub costuma pular horários agendados; assim o robô não depende deles."""
    fim = time.time() + minutos * 60
    while True:
        git_sincronizar()
        try:
            rodada()
        except SystemExit:
            raise
        except Exception as e:
            log("Erro na rodada:", e)
        salvar_no_git()
        agora = datetime.now(TZ)
        prox = agora.replace(second=0, microsecond=0) + timedelta(minutes=30 - agora.minute % 30)
        espera = (prox - agora).total_seconds()
        if time.time() + espera > fim:
            log("Fim do turno, chamando o próximo")
            break
        log(f"Próxima rodada às {prox:%H:%M}")
        time.sleep(espera)


if __name__ == "__main__":
    if "--continuo" in sys.argv:
        continuo(int(sys.argv[sys.argv.index("--continuo") + 1]))
    else:
        rodada(teste="--teste" in sys.argv)
