"""Robô @escolhidorei: palavra gospel motivacional em imagem e vídeo, com foto real de fundo.

Por dia (config_escolhido.json): 2 Reels, 2 posts parados no feed, 10 stories (5 imagem + 5 vídeo).
Uso:  python palavra.py --teste        -> gera amostras em cards_escolhido/teste, sem postar
      python palavra.py --continuo 325 -> fica ligado ~5h30, rodada a cada 30 min
"""
import json, math, os, random, re, subprocess, sys, time, wave, hashlib
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE = Path(__file__).parent
CFG = json.loads((BASE / "config_escolhido.json").read_text(encoding="utf-8"))
VERSOS = json.loads((BASE / "versiculos.json").read_text(encoding="utf-8"))
TZ = ZoneInfo(CFG["fuso"])
STATE_FILE = BASE / "estado_escolhido.json"
CARDS = BASE / "cards_escolhido"
CARDS.mkdir(exist_ok=True)
FONTE = BASE / "fonts" / "Montserrat.ttf"
GRAPH = "https://graph.facebook.com/v21.0"
TOKEN = os.getenv("IG_TOKEN", "")
IG_ID = CFG["instagram_id"]
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
m = re.search(r"\d{5,}-[0-9a-fA-F]{20,}", os.getenv("PIXABAY_API_KEY", ""))
PIXABAY_KEY = m.group(0) if m else ""
UA = {"User-Agent": "Mozilla/5.0 (RoboEscolhido)"}
W, H = 1080, 1920

TEMAS = ["fé", "prosperidade", "força", "alegria", "libertação"]
TITULOS = {"fé": "FÉ", "prosperidade": "PROSPERIDADE", "força": "FORÇA", "alegria": "ALEGRIA", "libertação": "LIBERTAÇÃO"}

# fotos reais por tema (Pixabay): só paisagem, céu, luz — nunca pessoas
FOTOS = {
    "fé": ["light rays clouds", "sunbeams sky", "cross sunset hill", "mountain sunrise light"],
    "prosperidade": ["wheat field sunset", "green valley river", "golden field sunlight", "orchard trees sunlight"],
    "força": ["eagle flying sky", "mountain peak sunrise", "waterfall rocks", "lion rock sunset"],
    "alegria": ["sunflower field", "spring flowers sunlight", "colorful sunrise sky", "meadow flowers"],
    "libertação": ["open sky clouds", "sea horizon sunrise", "bird flying sky", "road horizon sunrise"],
}
FOTO_PADRAO = ["sunrise clouds", "sky light rays", "mountains sunrise", "sea sunset", "calm lake mountains", "forest sunbeams"]
PROIBIDAS = {"woman", "man", "girl", "boy", "people", "person", "child", "model", "portrait", "face", "couple",
             "bikini", "fashion", "baby", "family", "dog", "cat", "car", "text", "halloween", "skull", "party", "money"}
FRASES = {
    "fé": ["Quando você não consegue ver o caminho, Deus já preparou a estrada.",
           "Fé não é ver para crer. É crer para ver o agir de Deus.",
           "O que é impossível para você é só o começo para Deus.",
           "Continue orando. Deus está trabalhando no que você ainda não vê.",
           "Deus não te trouxe até aqui para te abandonar agora."],
    "prosperidade": ["Deus vai abrir portas que nenhum homem pode fechar na sua vida.",
                     "O seu tempo de colheita está chegando. Não pare de semear.",
                     "Onde Deus te planta, Ele faz você florescer.",
                     "A bênção do Senhor está sobre a sua casa, o seu trabalho e a sua família.",
                     "Deus é especialista em transformar pouco em muito."],
    "força": ["Você é mais forte do que imagina, porque quem te sustenta é Deus.",
              "Pode cansar, mas não pode desistir. A vitória está perto.",
              "Deus não te deu um espírito de medo, mas de poder.",
              "Cada luta que você enfrentou te preparou para o que vem agora.",
              "Levanta a cabeça. O Senhor dos Exércitos luta por você."],
    "alegria": ["A alegria do Senhor é a sua força. Sorria, Deus está com você.",
                "Hoje é dia de agradecer pelo que Deus já fez e pelo que ainda vai fazer.",
                "O choro pode durar uma noite, mas a sua alegria vem pela manhã.",
                "Quem tem Deus no coração tem motivo para sorrir todos os dias.",
                "Deus vai trazer de volta o sorriso que a vida tentou roubar."],
    "libertação": ["Toda corrente que te prendia está sendo quebrada em nome de Jesus.",
                   "O seu passado não define o seu futuro. Em Cristo você é livre.",
                   "Solta o peso que não é seu. Deus cuida de você.",
                   "Onde está o Espírito do Senhor, aí há liberdade.",
                   "Hoje Deus te liberta do medo, da culpa e da ansiedade."],
}


def log(*a):
    print(datetime.now(TZ).strftime("%H:%M:%S"), *a, flush=True)


def carregar_estado():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"feitos": {}, "refs": [], "fotos": [], "frases": []}


def salvar_estado(st):
    hoje = datetime.now(TZ).date()
    st["feitos"] = {d: v for d, v in st["feitos"].items()
                    if (hoje - datetime.fromisoformat(d).date()).days < 3}
    st["refs"] = st["refs"][-40:]
    st["fotos"] = st["fotos"][-400:]
    st["frases"] = st["frases"][-60:]
    STATE_FILE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- conteúdo
def escolher_tema(st):
    """Gira entre os 5 temas para não repetir o mesmo seguido."""
    i = st.get("tema_i", random.randrange(len(TEMAS)))
    st["tema_i"] = (i + 1) % len(TEMAS)
    return TEMAS[i % len(TEMAS)]


def escolher_verso(st, tema):
    do_tema = [v for v in VERSOS if v.get("grupo") == tema] or VERSOS
    livres = [v for v in do_tema if v["ref"] not in st["refs"]] or do_tema
    v = random.choice(livres)
    st["refs"].append(v["ref"])
    return v


def gemini_texto(tema, v, st):
    """Frase motivacional de fé (texto principal do post) + legenda, escritas pelo Gemini.
    Se falhar, usa as frases reserva do tema."""
    if GEMINI_KEY:
        prompt = f"""Você escreve para o Instagram gospel @escolhidorei (bio: "Deus tem uma palavra pra você"), com 195 mil seguidores.
Tema deste post: {tema.upper()}. Versículo de apoio: {v['ref']} — "{v['texto']}".
Responda SÓ um JSON, em português do Brasil, com acentos corretos:
- "frase": uma frase MOTIVACIONAL de fé sobre {tema}, forte e marcante, falando direto com a pessoa (você/te),
  entre 50 e 120 caracteres, sem emoji, sem aspas, do tipo que a pessoa salva e compartilha. Não copie o versículo.
- "legenda": legenda do post com 3 a 5 linhas curtas: gancho na primeira linha, desenvolve a mensagem com carinho,
  cita o versículo {v['ref']} e termina pedindo para comentar "Amém" ou marcar alguém que precisa ouvir isso. Pode usar 1 ou 2 emojis.
Evite promessas de dinheiro fácil; prosperidade é bênção de Deus na vida, no trabalho e na família.
Não repita estas frases já usadas: {st['frases'][-20:]}"""
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.95}}
        for modelo in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-lite-latest", "gemini-flash-latest"]:
            b = json.loads(json.dumps(body))
            if modelo.startswith("gemini-2.5"):
                b["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_KEY}",
                                  json=b, timeout=40)
                if r.status_code != 200:
                    continue
                d = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                f = d.get("frase", "").strip().strip('"“”')
                if 30 <= len(f) <= 140 and d.get("legenda") and re.search(r"[áâãéêíóôõúç]", f + d["legenda"]):
                    st["frases"].append(f)
                    return f, d["legenda"].strip()
            except Exception:
                continue
        log("Gemini não respondeu; usando frase reserva")
    banco = FRASES.get(tema, sum(FRASES.values(), []))
    livres = [f for f in banco if f not in st["frases"][-15:]] or banco
    f = random.choice(livres)
    st["frases"].append(f)
    leg = (f"{f}\n\n📖 \"{v['texto']}\" ({v['ref']})\n\n"
           "Se essa palavra é pra você, comente \"Amém\" e marque alguém que precisa ouvir isso hoje 🙏")
    return f, leg


def hashtags():
    return "\n\n#palavradedeus #fé #gospel #deus #jesus #motivacaocrista #frasesdefe #escolhidorei"


# ---------------------------------------------------------------- foto real
def buscar_foto(tema, st):
    if not PIXABAY_KEY:
        raise RuntimeError("Sem chave do Pixabay: o @escolhidorei só posta com foto real")
    termos = FOTOS.get(tema, []) + random.sample(FOTO_PADRAO, 3)
    random.shuffle(termos)
    for termo in termos:
        try:
            r = requests.get("https://pixabay.com/api/", params={
                "key": PIXABAY_KEY, "q": termo, "image_type": "photo", "orientation": "vertical",
                "safesearch": "true", "per_page": 60, "order": "popular", "min_height": 1600}, timeout=30)
            hits = r.json().get("hits", [])
        except Exception as e:
            log("Pixabay falhou:", e)
            continue
        boas = [h for h in hits if str(h["id"]) not in st["fotos"]
                and not (set(t.strip() for t in h.get("tags", "").lower().split(",")) & PROIBIDAS)]
        if not boas:
            continue
        h = random.choice(boas[:20])
        dados = requests.get(h["largeImageURL"], timeout=60).content
        st["fotos"].append(str(h["id"]))
        log(f"Foto real: '{termo}' (Pixabay {h['id']})")
        from io import BytesIO
        return Image.open(BytesIO(dados)).convert("RGB")
    raise RuntimeError("Nenhuma foto real encontrada agora")


VIDEOS = {
    "fé": ["sky clouds sunbeams", "sunrise clouds timelapse", "light rays clouds"],
    "prosperidade": ["wheat field wind", "golden field sunset", "green field wind"],
    "força": ["waterfall", "mountain clouds", "ocean waves rocks"],
    "alegria": ["sunflowers", "flowers wind sunlight", "sunrise sky colorful"],
    "libertação": ["birds flying sky", "ocean horizon sunrise", "clouds sky timelapse"],
}


def buscar_video(tema, st, destino):
    """Filmagem real (Pixabay Vídeos) para o fundo dos Reels e stories em vídeo."""
    if not PIXABAY_KEY:
        raise RuntimeError("Sem chave do Pixabay: o @escolhidorei só posta com imagem real")
    termos = VIDEOS.get(tema, []) + ["sky clouds timelapse", "sunrise", "ocean waves"]
    for termo in termos:
        try:
            r = requests.get("https://pixabay.com/api/videos/", params={
                "key": PIXABAY_KEY, "q": termo, "safesearch": "true", "per_page": 50, "order": "popular"}, timeout=30)
            hits = r.json().get("hits", [])
        except Exception as e:
            log("Pixabay vídeos falhou:", e)
            continue
        boas = [h for h in hits if "v" + str(h["id"]) not in st["fotos"] and h.get("duration", 0) >= 8
                and not (set(t.strip() for t in h.get("tags", "").lower().split(",")) & PROIBIDAS)]
        if not boas:
            continue
        h = random.choice(boas[:20])
        vs = h["videos"]
        arq = next((vs[k] for k in ("large", "medium") if vs.get(k, {}).get("url") and vs[k].get("height", 0) >= 1080), None)
        if not arq:
            continue
        destino.write_bytes(requests.get(arq["url"], timeout=120).content)
        st["fotos"].append("v" + str(h["id"]))
        log(f"Vídeo real: '{termo}' (Pixabay {h['id']}, {arq.get('width')}x{arq.get('height')})")
        return destino
    raise RuntimeError("Nenhum vídeo real encontrado agora")


def cobrir(img, w, h):
    s = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * s), math.ceil(img.height * s)), Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


# ---------------------------------------------------------------- desenho
def fonte(tam, peso=700):
    f = ImageFont.truetype(str(FONTE), tam)
    try:
        f.set_variation_by_axes([peso])
    except Exception:
        pass
    return f


def quebrar(texto, f, largura, d):
    linhas, atual = [], ""
    for p in texto.split():
        t = (atual + " " + p).strip()
        if d.textlength(t, font=f) > largura and atual:
            linhas.append(atual)
            atual = p
        else:
            atual = t
    linhas.append(atual)
    return linhas


def escurecer(foto, w, h):
    """Escurece a foto para o texto branco aparecer bem."""
    fundo = cobrir(foto, w, h)
    camada = Image.new("RGB", (w, h), (8, 6, 16))
    y = np.linspace(0, 1, h)[:, None]
    alfa = (0.38 + 0.30 * np.exp(-((y - 0.45) ** 2) / 0.06)) * np.ones((1, w))
    alfa = alfa + 0.18 * np.clip((y - 0.72) / 0.2, 0, 1) ** 2  # escurece o rodapé aos poucos, sem faixa
    m = Image.fromarray((np.clip(alfa, 0, 0.85) * 255).astype(np.uint8))
    return Image.composite(camada, fundo, m)


def camadas_texto(tema, v, frase, w, h):
    """Quatro camadas transparentes (tema, frase grande, referência, @) para animar no vídeo."""
    esc = w / 1080
    dourado = (255, 214, 140, 255)
    def nova():
        return Image.new("RGBA", (w, h), (0, 0, 0, 0))
    L = []
    tam = 84
    while True:
        ff = fonte(int(tam * esc), 800)
        linhas = quebrar(frase, ff, 920 * esc, ImageDraw.Draw(nova()))
        if len(linhas) * tam * 1.28 <= h * 0.40 or tam <= 54:
            break
        tam -= 4
    passo = int(tam * esc * 1.28)
    topo = int(h * 0.46 - len(linhas) * passo / 2)
    # tema
    a = nova(); d = ImageDraw.Draw(a); f = fonte(int(40 * esc), 700); t = TITULOS.get(tema, "PALAVRA DE FÉ")
    d.text(((w - d.textlength(t, font=f)) / 2, topo - 120 * esc), t, font=f, fill=dourado)
    d.line([(w / 2 - 60 * esc, topo - 55 * esc), (w / 2 + 60 * esc, topo - 55 * esc)], fill=dourado, width=max(2, int(4 * esc)))
    L.append(a)
    # frase grande
    a = nova(); d = ImageDraw.Draw(a); y = topo
    for ln in linhas:
        lw = d.textlength(ln, font=ff)
        d.text(((w - lw) / 2 + 4, y + 4), ln, font=ff, fill=(0, 0, 0, 160))
        d.text(((w - lw) / 2, y), ln, font=ff, fill=(255, 255, 255, 255))
        y += passo
    L.append(a)
    # versículo de apoio (referência)
    a = nova(); d = ImageDraw.Draw(a); f = fonte(int(40 * esc), 600); t = v["ref"]
    d.text(((w - d.textlength(t, font=f)) / 2, y + 40 * esc), t, font=f, fill=dourado)
    L.append(a)
    # @
    a = nova(); d = ImageDraw.Draw(a); f = fonte(int(38 * esc), 800); t = CFG["arroba"].upper()
    tw = d.textlength(t, font=f); yb = h - 220 * esc
    d.rounded_rectangle([(w - tw) / 2 - 40 * esc, yb, (w + tw) / 2 + 40 * esc, yb + 80 * esc], radius=int(40 * esc), fill=(255, 255, 255, 235))
    d.text(((w - tw) / 2, yb + 17 * esc), t, font=f, fill=(30, 20, 40, 255))
    L.append(a)
    return L


def imagem(tema, v, frase, foto, formato, destino):
    w, h = (1080, 1350) if formato == "feed" else (W, H)
    fundo = escurecer(foto, w, h).convert("RGBA")
    for c in camadas_texto(tema, v, frase, w, h):
        fundo.alpha_composite(c)
    fundo.convert("RGB").save(destino, quality=92)
    return destino


def musica(destino, dur, semente):
    """Trilha calma original (sem direito autoral): acordes suaves com eco."""
    rnd = random.Random(semente)
    sr = 44100
    t = np.arange(int(sr * dur)) / sr
    progs = [[[60, 64, 67, 72], [57, 60, 64, 69], [53, 57, 60, 65], [55, 59, 62, 67]],
             [[53, 57, 60, 65], [55, 59, 62, 67], [57, 60, 64, 69], [52, 55, 60, 64]],
             [[62, 66, 69, 74], [59, 62, 66, 71], [55, 59, 62, 67], [57, 61, 64, 69]],
             [[55, 59, 62, 67], [52, 55, 59, 64], [48, 52, 55, 60], [50, 54, 57, 62]]]
    prog = rnd.choice(progs)
    passo = dur / 4
    s = np.zeros_like(t)
    for i, ac in enumerate(prog):
        a, b = i * passo, i * passo + passo * 1.2
        m_ = (t >= a) & (t < b)
        tt = t[m_] - a
        env = np.minimum(1, tt / 1.2) * np.minimum(1, np.maximum(0, (b - a - tt)) / 1.2)
        for n in ac:
            f = 440 * 2 ** ((n - 69) / 12)
            s[m_] += env * (np.sin(2 * np.pi * f * tt) + 0.3 * np.sin(4 * np.pi * f * tt + 0.5) + 0.15 * np.sin(np.pi * f * tt))
    out = s.copy()
    for dl, g in [(0.23, 0.35), (0.41, 0.25), (0.67, 0.18)]:
        k = int(dl * sr)
        out[k:] += g * s[:-k]
    out *= np.minimum(1, t / 1.5) * np.minimum(1, (dur - t) / 1.5)
    out = out / (np.abs(out).max() + 1e-9) * 0.5
    st = np.stack([out, np.roll(out, int(0.012 * sr))], 1)
    with wave.open(str(destino), "wb") as wv:
        wv.setnchannels(2); wv.setsampwidth(2); wv.setframerate(sr)
        wv.writeframes((st * 32767).astype(np.int16).tobytes())


def video(tema, v, frase, fundo_mp4, destino, dur=12):
    """Vídeo 9:16: filmagem real de fundo (cortada no centro), escurecida, com o texto entrando aos poucos e trilha calma."""
    pasta = destino.parent
    L = camadas_texto(tema, v, frase, W, H)
    # véu escuro igual ao das imagens
    y = np.linspace(0, 1, H)[:, None]
    alfa = (0.38 + 0.30 * np.exp(-((y - 0.45) ** 2) / 0.06)) * np.ones((1, W))
    alfa = alfa + 0.18 * np.clip((y - 0.72) / 0.2, 0, 1) ** 2
    veu = np.zeros((H, W, 4), np.uint8); veu[..., :3] = (8, 6, 16); veu[..., 3] = (np.clip(alfa, 0, 0.85) * 255).astype(np.uint8)
    pngs = [pasta / f"_veu_{destino.stem}.png"]
    Image.fromarray(veu, "RGBA").save(pngs[0])
    for i, c in enumerate(L):
        p = pasta / f"_txt{i}_{destino.stem}.png"; c.save(p); pngs.append(p)
    trilha = destino.with_suffix(".wav")
    musica(trilha, dur, destino.name)
    inicio = [0.3, 1.0, 4.0, 5.2]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(fundo_mp4)]
    for p in pngs:
        cmd += ["-loop", "1", "-i", str(p)]
    cmd += ["-i", str(trilha)]
    f = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,"
         f"trim=0:{dur},setpts=PTS-STARTPTS,format=rgba[b0]"]
    f.append(f"[1:v]format=rgba,trim=0:{dur}[veu]")
    f.append("[b0][veu]overlay=0:0[b1]")
    ult = "b1"
    for i, s0 in enumerate(inicio[:len(L)]):
        f.append(f"[{i + 2}:v]format=rgba,trim=0:{dur},fade=in:st={s0}:d=0.8:alpha=1[t{i}]")
        f.append(f"[{ult}][t{i}]overlay=0:0[b{i + 2}]")
        ult = f"b{i + 2}"
    f.append(f"[{ult}]fade=out:st={dur - 0.8}:d=0.8,format=yuv420p[vout]")
    cmd += ["-filter_complex", ";".join(f), "-map", "[vout]", "-map", f"{len(pngs) + 1}:a", "-t", str(dur),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "30", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", str(destino)]
    subprocess.run(cmd, check=True)
    for p in pngs + [trilha]:
        p.unlink(missing_ok=True)
    return destino


# ---------------------------------------------------------------- Instagram e GitHub
def ig(metodo, caminho, **params):
    params["access_token"] = TOKEN
    r = requests.request(metodo, f"{GRAPH}/{caminho}", params=params if metodo == "GET" else None,
                         data=params if metodo != "GET" else None, timeout=90)
    d = r.json()
    if "error" in d:
        raise RuntimeError(f"Instagram: {d['error'].get('message')}")
    return d


def uso_do_dia():
    try:
        return ig("GET", f"{IG_ID}/content_publishing_limit", fields="quota_usage")["data"][0].get("quota_usage", 0)
    except Exception as e:
        log("Não consegui ler o limite:", e)
        return 0


def publicar(url, tipo, legenda=""):
    eh_video = url.endswith(".mp4")
    p = {"video_url": url} if eh_video else {"image_url": url}
    if tipo.startswith("story"):
        p["media_type"] = "STORIES"
    elif tipo == "reels":
        p.update(media_type="REELS", share_to_feed="true", caption=legenda)
    else:
        p["caption"] = legenda
    cid = ig("POST", f"{IG_ID}/media", **p)["id"]
    for _ in range(60 if eh_video else 20):
        s = ig("GET", cid, fields="status_code").get("status_code")
        if s == "FINISHED":
            break
        if s == "ERROR":
            raise RuntimeError("Instagram recusou a mídia")
        time.sleep(5)
    return ig("POST", f"{IG_ID}/media_publish", creation_id=cid)["id"]


def git(*a):
    return subprocess.run(["git", *a], capture_output=True)


def git_sincronizar():
    git("rebase", "--abort"); git("merge", "--abort"); git("checkout", "-q", "main")
    git("pull", "-q", "--rebase", "-X", "theirs", "origin", "main")


def git_enviar():
    for _ in range(4):
        if git("push", "-q", "origin", "HEAD:main").returncode == 0:
            return True
        git_sincronizar()
        time.sleep(3)
    return False


def subir(caminho):
    repo = os.getenv("GITHUB_REPOSITORY")
    if not repo:
        raise RuntimeError("Fora do GitHub: sem como hospedar")
    git("add", str(caminho)); git("commit", "-q", "-m", f"escolhido {caminho.name}")
    if not git_enviar():
        raise RuntimeError("Não consegui enviar para o GitHub")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip()
    rel = caminho.relative_to(BASE).as_posix()
    # vídeo pelo jsDelivr (entrega como video/mp4, o Instagram exige); imagem pelo raw do GitHub
    url = (f"https://cdn.jsdelivr.net/gh/{repo}@{sha}/{rel}" if caminho.suffix == ".mp4"
           else f"https://raw.githubusercontent.com/{repo}/{sha}/{rel}")
    for _ in range(15):
        try:
            if requests.head(url, timeout=30, allow_redirects=True).status_code == 200:
                break
        except Exception:
            pass
        time.sleep(4)
    return url


def limpar_antigos():
    limite = time.time() - 3 * 86400
    for f in CARDS.glob("*.*"):
        if f.stat().st_mtime < limite:
            f.unlink()


# ---------------------------------------------------------------- agenda
def produzir(tipo, st, pasta, agora):
    tema = escolher_tema(st)
    v = escolher_verso(st, tema)
    frase, legenda = gemini_texto(tema, v, st)
    nome = f"{tipo}_{agora:%Y%m%d_%H%M}"
    if tipo in ("reels", "story_video"):
        bruto = buscar_video(tema, st, pasta / f"_bruto_{nome}.mp4")
        arq = video(tema, v, frase, bruto, pasta / f"{nome}.mp4")
        bruto.unlink(missing_ok=True)
    else:
        foto = buscar_foto(tema, st)
        arq = imagem(tema, v, frase, foto, "feed" if tipo == "feed" else "story", pasta / f"{nome}.jpg")
    return arq, legenda + hashtags(), v


def rodada():
    st = carregar_estado()
    agora = datetime.now(TZ)
    hoje = agora.date().isoformat()
    feitos = st["feitos"].setdefault(hoje, [])
    for slot in CFG["agenda"]:
        hh, mm = map(int, slot["hora"].split(":"))
        quando = agora.replace(hour=hh, minute=mm, second=0, microsecond=0)
        chave = f"{slot['hora']}-{slot['tipo']}"
        if chave in feitos or agora < quando - timedelta(minutes=2) or agora - quando > timedelta(hours=2):
            continue
        if uso_do_dia() >= CFG.get("limite_seguro_por_dia", 48):
            log("Limite do Instagram perto do fim; pulando")
            break
        try:
            arq, legenda, v = produzir(slot["tipo"], st, CARDS, agora)
            url = subir(arq)
            pid = publicar(url, slot["tipo"], legenda)
            log(f"{slot['tipo'].upper()} publicado: {pid} {v['ref']}")
            feitos.append(chave)
        except Exception as e:
            log(f"Erro em {chave}:", e)
        salvar_estado(st)
    salvar_estado(st)
    limpar_antigos()


def salvar_no_git():
    git("add", "-A", STATE_FILE.name, CARDS.name)
    if git("commit", "-q", "-m", "estado escolhido").returncode == 0:
        git_enviar()


def continuo(minutos):
    fim = time.time() + minutos * 60
    while True:
        git_sincronizar()
        try:
            rodada()
        except Exception as e:
            log("Erro na rodada:", e)
        salvar_no_git()
        agora = datetime.now(TZ)
        prox = agora.replace(second=0, microsecond=0) + timedelta(minutes=30 - agora.minute % 30)
        espera = (prox - agora).total_seconds()
        if time.time() + espera > fim:
            log("Fim do turno, chamando o próximo")
            break
        time.sleep(max(5, espera + 5))


def teste():
    st = carregar_estado()
    pasta = CARDS / "teste"
    pasta.mkdir(exist_ok=True)
    agora = datetime.now(TZ)
    for tipo in ("feed", "story_imagem", "reels"):
        arq, legenda, v = produzir(tipo, st, pasta, agora)
        log("Teste:", arq.name, v["ref"])
        print(legenda)


if __name__ == "__main__":
    if "--teste" in sys.argv:
        teste()
    elif "--continuo" in sys.argv:
        continuo(int(sys.argv[sys.argv.index("--continuo") + 1]))
    else:
        rodada()
