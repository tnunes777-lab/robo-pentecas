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
PERFIL = os.getenv("PERFIL", "escolhido") or "escolhido"
# escolhido = @bara_haja_luz (arquivos *_escolhido); pentecas = @ospentecasoficial (arquivos *_pentecas_palavra)
SUF = "escolhido" if PERFIL == "escolhido" else f"{PERFIL}_palavra"
CFG = json.loads((BASE / f"config_{SUF}.json").read_text(encoding="utf-8"))
VERSOS = json.loads((BASE / "versiculos.json").read_text(encoding="utf-8"))
TZ = ZoneInfo(CFG["fuso"])
STATE_FILE = BASE / f"estado_{SUF}.json"
CARDS = BASE / f"cards_{SUF}"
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
    "fé": ["open bible", "bible reading light", "cross sunset hill", "light rays clouds"],
    "prosperidade": ["wheat field sunset", "green valley river", "golden field sunlight", "orchard trees sunlight"],
    "força": ["eagle flying sky", "mountain peak sunrise", "waterfall rocks", "lion rock sunset"],
    "alegria": ["sunflower field", "spring flowers sunlight", "colorful sunrise sky", "meadow flowers"],
    "libertação": ["open sky clouds", "sea horizon sunrise", "bird flying sky", "road horizon sunrise"],
}
FOTO_PADRAO = ["open bible", "bible candle", "sky light rays", "mountains sunrise", "sea sunset", "dark clouds light"]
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

# cada perfil pode trocar os temas, frases e fotos pelo config
TEMAS = CFG.get("temas", TEMAS)
TITULOS.update(CFG.get("titulos", {}))
FOTOS.update(CFG.get("fotos", {}))
FRASES.update(CFG.get("frases", {}))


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
    grupos = CFG.get("grupo_verso", {}).get(tema, [tema])
    do_tema = [v for v in VERSOS if v.get("grupo") in grupos] or VERSOS
    livres = [v for v in do_tema if v["ref"] not in st["refs"]] or do_tema
    v = random.choice(livres)
    st["refs"].append(v["ref"])
    return v


def gemini_texto(tema, v, st):
    """Frase motivacional de fé (texto principal do post) + legenda, escritas pelo Gemini.
    Se falhar, usa as frases reserva do tema."""
    if GEMINI_KEY:
        prompt = f"""Você escreve para o Instagram gospel {CFG['arroba']} ({CFG.get('descricao', 'palavra de Deus e motivação cristã')}).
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
    return "\n\n#palavradedeus #fé #gospel #deus #jesus #motivacaocrista #frasesdefe #" + CFG["arroba"].lstrip("@").replace(".", "").replace("_", "")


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
    "fé": ["bible pages", "candle flame", "sky clouds sunbeams", "light rays clouds"],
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
    """Estilo do @escolhidorei: foto quase em preto e branco, bem escura, para a letra fina branca aparecer."""
    fundo = cobrir(foto, w, h)
    cinza = fundo.convert("L").convert("RGB")
    fundo = Image.blend(fundo, cinza, 0.75)
    return Image.blend(fundo, Image.new("RGB", (w, h), (6, 6, 8)), 0.70)


def camadas_texto(tema, v, frase, w, h):
    """Três camadas transparentes no estilo do perfil: frase entre aspas (letra fina), versículo e @escolhidorei."""
    esc = w / 1080
    branco = (238, 238, 238, 255)
    def nova():
        return Image.new("RGBA", (w, h), (0, 0, 0, 0))
    texto = "\u201c" + frase.strip().rstrip(".") + "\u201d"
    tam = 88
    while True:
        ff = fonte(int(tam * esc), 300)
        linhas = quebrar(texto, ff, 960 * esc, ImageDraw.Draw(nova()))
        if len(linhas) * tam * 1.22 <= h * 0.32 or tam <= 52:
            break
        tam -= 4
    passo = int(tam * esc * 1.22)
    topo = int(h * 0.44 - len(linhas) * passo / 2)
    L = []
    a = nova(); d = ImageDraw.Draw(a); y = topo
    for ln in linhas:
        lw = d.textlength(ln, font=ff)
        d.text(((w - lw) / 2, y), ln, font=ff, fill=branco)
        y += passo
    L.append(a)
    a = nova(); d = ImageDraw.Draw(a); f = fonte(int(76 * esc), 300); t = v["ref"]
    yr = y + 60 * esc
    d.text(((w - d.textlength(t, font=f)) / 2, yr), t, font=f, fill=branco)
    L.append(a)
    a = nova(); d = ImageDraw.Draw(a); f = fonte(int(46 * esc), 700); t = CFG["arroba"]
    d.text(((w - d.textlength(t, font=f)) / 2, yr + 150 * esc), t, font=f, fill=(255, 255, 255, 255))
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
    # véu escuro igual ao das imagens + tira quase toda a cor
    veu = Image.new("RGBA", (W, H), (6, 6, 8, int(255 * 0.70)))
    pngs = [pasta / f"_veu_{destino.stem}.png"]
    veu.save(pngs[0])
    for i, c in enumerate(L):
        p = pasta / f"_txt{i}_{destino.stem}.png"; c.save(p); pngs.append(p)
    trilha = destino.with_suffix(".wav")
    musica(trilha, dur, destino.name)
    inicio = [0.5, 2.6, 3.6]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(fundo_mp4)]
    for p in pngs:
        cmd += ["-loop", "1", "-i", str(p)]
    cmd += ["-i", str(trilha)]
    f = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,"
         f"trim=0:{dur},setpts=PTS-STARTPTS,hue=s=0.25,format=rgba[b0]"]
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


# ---------------------------------------------------------------- vídeo narrado (estilo reflexão, voz marcante)
FONTE_MAO = BASE / "fonts" / "Caveat-Bold.ttf"
VOZ = "pt-BR-AntonioNeural"
VIDEOS_CLIMA = ["rain city night", "rain window", "storm clouds", "rain road night", "foggy forest",
                "dark clouds timelapse", "rain street", "night lake fog", "sunset clouds dark"]
ROTEIROS = [
    ["Deus não tá dizendo que vai ser fácil.", "Ele tá dizendo que você não vai sozinho.", "Cada lágrima que caiu,", "Ele guardou.", "Levanta a cabeça.", "O seu tempo vai chegar."],
    ["Vai ter dias difíceis.", "Vai ter noites longas.", "Mas não troque a sua fé", "por um momento de dor.", "Quem prometeu é fiel."],
    ["Você chorou em silêncio,", "achando que ninguém viu.", "Mas o céu viu.", "E Deus está trabalhando", "no que você ainda não enxerga."],
    ["Não é o fim.", "É só o começo do que Deus vai fazer.", "O que te derrubou", "vai virar testemunho.", "Pode acreditar."],
    ["Tem coisa que só a oração resolve.", "Dobra o joelho.", "Entrega o peso.", "E deixa Deus agir", "do jeito Dele, no tempo Dele."],
]


def gemini_roteiro(tema, st):
    """Roteiro curto e emocionante (5 a 7 frases curtas) para narração + legenda."""
    if GEMINI_KEY:
        prompt = f"""Você escreve roteiros de vídeos curtos de reflexão cristã para o Instagram {CFG['arroba']} ({CFG.get('descricao', 'palavra de Deus e motivação cristã')}).
Tema: {tema}. Estilo: frases curtas, fortes e emocionantes, falando direto com a pessoa (você), como uma pregação curta
em tom de desabafo e esperança. Exemplo de ritmo: "Deus não tá dizendo que vai ser fácil." / "Ele tá dizendo que você não vai sozinho."
Responda SÓ um JSON em português do Brasil, com acentos corretos:
- "linhas": lista de 5 a 7 frases curtas (no máximo 9 palavras cada), que juntas formam uma mensagem completa de 15 a 25 segundos.
- "legenda": legenda do Reels com 3 a 4 linhas curtas, terminando pedindo para comentar "Amém" ou marcar alguém. 1 ou 2 emojis.
Nada de "lei da atração", promessa de dinheiro fácil ou nomes de pessoas. Não repita: {st['frases'][-10:]}"""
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
                linhas = [l.strip().strip('"') for l in d.get("linhas", []) if l.strip()]
                if 4 <= len(linhas) <= 8 and all(len(l) <= 70 for l in linhas) and re.search(r"[áâãéêíóôõúç]", " ".join(linhas)):
                    st["frases"].append(linhas[0])
                    return linhas, d.get("legenda", "").strip()
            except Exception:
                continue
        log("Gemini não fez o roteiro; usando roteiro reserva")
    livres = [r for r in ROTEIROS if r[0] not in st["frases"][-8:]] or ROTEIROS
    linhas = random.choice(livres)
    st["frases"].append(linhas[0])
    leg = " ".join(linhas[:2]) + "\n\nSe essa palavra é pra você, comente \"Amém\" e marque alguém que precisa ouvir isso hoje 🙏"
    return linhas, leg


def narrar(linhas, pasta, nome):
    """Narra cada frase com a voz Antonio (grave, pausada) e junta tudo. Devolve (arquivo, [(início, fim), ...])."""
    import asyncio, edge_tts
    partes, tempos, t = [], [], 0.6
    pausa = 0.45
    for i, l in enumerate(linhas):
        mp3 = pasta / f"_voz{i}_{nome}.mp3"
        async def falar(texto=l, destino=mp3):
            await edge_tts.Communicate(texto, VOZ, rate="-12%", pitch="-8Hz").save(str(destino))
        asyncio.run(falar())
        d = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                           "-of", "csv=p=0", str(mp3)]).decode().strip())
        tempos.append((t, t + d))
        partes.append(mp3)
        t += d + pausa
    # junta: silêncio inicial + falas com pausas
    voz = pasta / f"_voz_{nome}.wav"
    filtros, entradas = [], []
    for i, (p, (a, _)) in enumerate(zip(partes, tempos)):
        entradas += ["-i", str(p)]
        filtros.append(f"[{i}:a]adelay={int(a * 1000)}|{int(a * 1000)},aresample=44100[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(partes)))
    filtros.append(f"{mix}amix=inputs={len(partes)}:normalize=0,volume=1.6[v]")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *entradas, "-filter_complex", ";".join(filtros),
                    "-map", "[v]", "-ac", "2", str(voz)], check=True)
    for p in partes:
        p.unlink(missing_ok=True)
    return voz, tempos


def camada_linha(texto, w, h):
    """Uma frase em letra de mão, branca, no meio da tela (como os vídeos de reflexão)."""
    a = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(a)
    tam = 86
    while True:
        f = ImageFont.truetype(str(FONTE_MAO), tam)
        linhas = quebrar(texto, f, 900, d)
        if len(linhas) <= 3 or tam <= 56:
            break
        tam -= 6
    passo = int(tam * 1.15)
    y = int(h * 0.47 - len(linhas) * passo / 2)
    for ln in linhas:
        lw = d.textlength(ln, font=f)
        for dx, dy in ((3, 3), (2, 2)):
            d.text(((w - lw) / 2 + dx, y + dy), ln, font=f, fill=(0, 0, 0, 170))
        d.text(((w - lw) / 2, y), ln, font=f, fill=(255, 255, 255, 255))
        y += passo
    return a


def camada_arroba(w, h):
    a = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(a)
    f = fonte(34, 600)
    t = CFG["arroba"]
    d.text(((w - d.textlength(t, font=f)) / 2, h - 170), t, font=f, fill=(255, 255, 255, 190))
    return a


def video_narrado(tema, linhas, fundo_mp4, destino):
    """Vídeo 9:16 com filmagem real de clima (chuva, nuvens, neblina), frases aparecendo uma a uma
    no ritmo da narração, voz marcante e trilha calma bem baixa."""
    pasta = destino.parent
    voz, tempos = narrar(linhas, pasta, destino.stem)
    dur = min(60, tempos[-1][1] + 1.6)
    trilha = destino.with_suffix(".trilha.wav")
    musica(trilha, dur, destino.name)
    pngs = []
    for i, l in enumerate(linhas):
        p = pasta / f"_l{i}_{destino.stem}.png"; camada_linha(l, W, H).save(p); pngs.append(p)
    arroba = pasta / f"_arroba_{destino.stem}.png"; camada_arroba(W, H).save(arroba)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(fundo_mp4)]
    for p in pngs + [arroba]:
        cmd += ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(p)]
    cmd += ["-i", str(voz), "-i", str(trilha)]
    f = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,trim=0:{dur:.2f},"
         f"setpts=PTS-STARTPTS,hue=s=0.55,eq=brightness=-0.10:contrast=1.05,format=rgba[b0]"]
    ult = "b0"
    for i, (a, b) in enumerate(tempos):
        fim = (tempos[i + 1][0] - 0.05) if i + 1 < len(tempos) else dur - 0.6
        f.append(f"[{i + 1}:v]format=rgba,fade=in:st={max(0, a - 0.15):.2f}:d=0.35:alpha=1,"
                 f"fade=out:st={max(a, fim - 0.3):.2f}:d=0.3:alpha=1[t{i}]")
        f.append(f"[{ult}][t{i}]overlay=0:0[b{i + 1}]")
        ult = f"b{i + 1}"
    k = len(pngs) + 1
    f.append(f"[{ult}][{k}:v]overlay=0:0,fade=in:st=0:d=0.6,fade=out:st={dur - 0.7:.2f}:d=0.7,format=yuv420p[vout]")
    f.append(f"[{k + 2}:a]volume=0.16[mus];[{k + 1}:a][mus]amix=inputs=2:normalize=0:duration=longest,"
             f"afade=t=out:st={dur - 0.8:.2f}:d=0.8[aout]")
    cmd += ["-filter_complex", ";".join(f), "-map", "[vout]", "-map", "[aout]", "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "30", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(destino)]
    subprocess.run(cmd, check=True)
    for p in pngs + [arroba, voz, trilha]:
        p.unlink(missing_ok=True)
    return destino


def buscar_video_clima(st, destino):
    """Filmagem real com clima de reflexão: chuva, nuvens, neblina, estrada à noite."""
    if not PIXABAY_KEY:
        raise RuntimeError("Sem chave do Pixabay")
    termos = random.sample(VIDEOS_CLIMA, len(VIDEOS_CLIMA))
    for termo in termos:
        try:
            hits = requests.get("https://pixabay.com/api/videos/", params={
                "key": PIXABAY_KEY, "q": termo, "safesearch": "true", "per_page": 50, "order": "popular"}, timeout=30).json().get("hits", [])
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
        log(f"Vídeo real (clima): '{termo}' (Pixabay {h['id']})")
        return destino
    raise RuntimeError("Nenhum vídeo de clima encontrado")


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


NARRADOS = set()  # vídeos com voz feita por IA: recebem o rótulo "Informações de IA" do Instagram


def publicar(url, tipo, legenda="", ia=False):
    eh_video = url.endswith(".mp4")
    p = {"video_url": url} if eh_video else {"image_url": url}
    if tipo.startswith("story"):
        p["media_type"] = "STORIES"
    elif tipo == "reels":
        p.update(media_type="REELS", share_to_feed="true", caption=legenda)
    else:
        p["caption"] = legenda
    if ia:
        p["is_ai_generated"] = "true"  # regra da Meta: voz realista feita por IA precisa do rótulo
    try:
        cid = ig("POST", f"{IG_ID}/media", **p)["id"]
    except Exception as e:
        if not ia:
            raise
        log("Instagram não aceitou o rótulo de IA neste formato, postando sem ele:", e)
        p.pop("is_ai_generated", None)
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
        try:
            linhas, leg_n = gemini_roteiro(tema, st)
            bruto = buscar_video_clima(st, pasta / f"_bruto_{nome}.mp4")
            arq = video_narrado(tema, linhas, bruto, pasta / f"{nome}.mp4")
            NARRADOS.add(arq.name)
            bruto.unlink(missing_ok=True)
            if leg_n:
                legenda = leg_n
            return arq, legenda + hashtags(), v
        except Exception as e:
            log("Vídeo narrado falhou, fazendo o vídeo simples:", e)
        bruto = buscar_video(tema, st, pasta / f"_bruto_{nome}.mp4")
        arq = video(tema, v, frase, bruto, pasta / f"{nome}.mp4")
        bruto.unlink(missing_ok=True)
    else:
        foto = buscar_foto(tema, st)
        arq = imagem(tema, v, frase, foto, "feed" if tipo == "feed" else "story", pasta / f"{nome}.jpg")
    return arq, legenda + hashtags(), v


def atualizar_arroba():
    """Lê o @ atual direto do Instagram: se o nome do perfil mudar, os cards mudam sozinhos."""
    try:
        u = ig("GET", IG_ID, fields="username").get("username")
        if u and CFG.get("arroba") != "@" + u:
            log("Novo @ do perfil:", "@" + u)
            CFG["arroba"] = "@" + u
    except Exception as e:
        log("Não consegui ler o @ do perfil:", e)


def rodada():
    atualizar_arroba()
    st = carregar_estado()
    agora = datetime.now(TZ)
    hoje = agora.date().isoformat()
    feitos = st["feitos"].setdefault(hoje, [])
    slots = []
    for slot in CFG["agenda"]:
        hh, mm = map(int, slot["hora"].split(":"))
        slots.append((agora.replace(hour=hh, minute=mm, second=0, microsecond=0), f"{slot['hora']}-{slot['tipo']}", slot))
    for av in CFG.get("avulsos", []):  # pedidos pontuais: {"quando": "2026-12-11 23:05", "tipo": "story_imagem"}
        q = datetime.strptime(av["quando"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        if q.date() == agora.date():
            slots.append((q, f"avulso-{av['quando']}-{av['tipo']}", av))
    for quando, chave, slot in slots:
        if chave in feitos or agora < quando - timedelta(minutes=2) or agora - quando > timedelta(hours=2):
            continue
        if uso_do_dia() >= CFG.get("limite_seguro_por_dia", 48):
            log("Limite do Instagram perto do fim; pulando")
            break
        try:
            if slot.get("partes"):  # vídeo do Tiago enviado em pedaços (o envio pelo navegador aceita arquivos pequenos)
                arq = CARDS / slot["arquivo"].split("/")[-1]
                with open(arq, "wb") as saida:
                    for p in slot["partes"]:
                        saida.write((BASE / p).read_bytes())
                legenda = slot.get("legenda", "") + hashtags()
                v = {"ref": arq.name}
            elif slot.get("arquivo"):  # vídeo/imagem já pronto (ex.: amostra aprovada pelo Tiago)
                arq, legenda = BASE / slot["arquivo"], slot.get("legenda", "") + hashtags()
                v = {"ref": slot["arquivo"]}
            else:
                arq, legenda, v = produzir(slot["tipo"], st, CARDS, agora)
            url = subir(arq)
            pid = publicar(url, slot["tipo"], legenda, ia=arq.name in NARRADOS or bool(slot.get("ia")))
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
        for av in CFG.get("avulsos", []):
            q = datetime.strptime(av["quando"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
            if agora < q < prox:
                prox = q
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
