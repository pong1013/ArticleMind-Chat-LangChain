# OwnChat

**Turn your documents into an AI you can share.**

Let recruiters ask about your work, give customers answers from your product docs, or make your team's knowledge easier to find. Set up OwnChat in your browser and share a link to your chat.

- **Bring your own knowledge.** Upload PDF, DOCX, Markdown, TXT or CSV files, or add a public webpage.
- **Choose your models.** Start with Gemini's free tier, try Groq or OpenRouter for chat, or run Ollama on your own hardware.
- **Decide who can ask.** Open your chat to guests, require sign-in, or offer preset answers that use zero model tokens when opened.

## Quick start

With Docker Compose v2, Git and OpenSSL installed, run:

```sh
git clone https://github.com/pong1013/ArticleMind-Chat-LangChain.git
cd ArticleMind-Chat-LangChain
if [ ! -e .env ]; then
  (umask 077; printf 'OWNCHAT_SETUP_CODE=%s\n' "$(openssl rand -hex 24)" > .env)
fi
docker compose up --build -d
```

Open [the admin page](http://localhost:3000/admin). Use the Setup Code in your local `.env` to claim your admin account, then choose your models, add a source and start setup. When it's ready, open [your chat](http://localhost:3000/chat).

[User guide](docs/user-guide.md) · [Free models and quota resets](docs/user-guide.md#choose-a-model)
