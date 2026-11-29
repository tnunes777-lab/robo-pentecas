# Robô Pentecas

Posta notícias automaticamente no Instagram do Os Pentecas.

- **Stories:** 1 a cada 30 minutos, das 6h à 0h30 (até 38 por dia)
- **Feed:** 12 por dia — 3 geopolítica, 3 tecnologia, 3 política, 3 mundo cristão
- **Fontes:** canais públicos do Telegram e sites de notícias cristãs (lista em `config.json`)

## Onde mexer
- `config.json` → canais do Telegram, horários do feed, hashtags, limites
- Aba **Actions** → ver cada rodada e rodar na mão ("Run workflow")

## Chaves (Settings → Secrets and variables → Actions)
- `IG_TOKEN` → chave do Instagram (vence em 27/01/2027)
- `GEMINI_API_KEY` → opcional; reescreve as notícias com outras palavras e faz o resumo
