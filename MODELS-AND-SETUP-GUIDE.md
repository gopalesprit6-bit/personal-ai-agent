# Models & Setup Guide

Plain-language guide for the personal AI agent: how to add a model yourself,
how to run the agent on a Windows PC, and how to run it on a Kali Linux VM.
For the short version, see `README.md`.

## The models already registered

`models.json` ships with 12 example models — a curated list, not every
model that exists. Hugging Face alone lists around 3,286,119 models, so
nobody registers them all. The watcher checks the model hubs every 6 hours
and records genuinely new releases in `data/new-models.json`; you pick the
ones you want and add them yourself.

| Model | Where it runs | What it is good for |
|---|---|---|
| Llama 3.2 3B | Local (Ollama) | Light chat, small laptop |
| Llama 3.1 8B | Local (Ollama) | General chat |
| Qwen 2.5 Coder 7B | Local (Ollama) | Coding |
| Qwen 2.5 7B | Local (Ollama) | General chat |
| Mistral 7B | Local (Ollama) | General chat |
| DeepSeek R1 7B | Local (Ollama) | Chat + reasoning/code |
| Gemma 2 9B | Local (Ollama) | General chat |
| LLaVA 7B | Local (Ollama) | Chat + images (vision) |
| Llama 3.3 70B | Local (Ollama) | Needs ~40 GB RAM — will NOT fit on a normal laptop |
| DeepSeek V3 | Hosted (DeepSeek API) | Chat + code |
| Llama 3.3 70B (Groq) | Hosted (Groq API) | Chat + code — the practical way to use the 70B model |
| Gemini 2.0 Flash | Hosted (Google AI Studio) | Chat + code + vision — **recommended for long autonomous work** |

The recommended pick for long Agent jobs is **Gemini 2.0 Flash**: its key
is free, it is strong at tool calling, it has a 1M-token context window,
and it handles text, code and images. That is the model the Auto router
will prefer for multi-step work once its key is in `.env`.

## Adding a model yourself

### A local (Ollama) model

1. Find the model's name on the Ollama library: https://ollama.com/library
   (for example `llama3.2:3b`, `mistral:7b`).
2. Pull it once on the machine that runs the agent:

   ```bash
   ollama pull mistral:7b
   ```

3. Add one entry to the `models` list in `models.json`:

   ```json
   {"id": "mistral:7b", "display_name": "Mistral 7B (local)",
    "provider": "ollama", "capabilities": ["chat"]}
   ```

   `id` must match the Ollama model name exactly. `capabilities` is any
   combination of `chat`, `code`, `vision`, `audio` — these tags are what
   the router and Team mode use to pick the right model, so tag honestly
   (do not give a text-only model the `vision` tag).

### A hosted model

1. Get an API key from that provider's website (see the key sources below).
2. Put the key in `.env` — one line, no quotes:

   ```
   GROQ_API_KEY=your-key-here
   ```

3. Add one entry to the `models` list in `models.json`:

   ```json
   {"id": "llama-3.3-70b-versatile", "display_name": "Llama 3.3 70B (Groq)",
    "provider": "openai-compatible", "capabilities": ["chat", "code"],
    "api_key_env": "GROQ_API_KEY",
    "base_url": "https://api.groq.com/openai/v1"}
   ```

   `id` is the provider's model name, `api_key_env` is the exact `.env`
   variable name holding the key, and `base_url` is the provider's
   OpenAI-compatible API address.

### After adding a model

Restart the backend so it re-reads `models.json` and `.env`:

- Linux / macOS: `./start.sh` (or `systemctl --user restart personal-ai-agent`
  if you use the systemd service)
- Windows: double-click `start-agent.bat` (or restart the Task Scheduler
  task)

Then check that it shows as available:

- Open `http://localhost:8000/api/models` in the browser — every entry
  lists `"available": true` or `false`.
- A local model shows available when Ollama is running. If you did not
  pull it yet, the first chat with it tells you the exact
  `ollama pull <id>` command to run.
- A hosted model shows available only when its key is in `.env`.

### Where keys come from

| Key | Get it at | Cost |
|---|---|---|
| `GEMINI_API_KEY` | https://aistudio.google.com/apikey | Free, no card needed |
| `GROQ_API_KEY` | https://console.groq.com/keys | Free tier available |
| `DEEPSEEK_API_KEY` | https://platform.deepseek.com/api_keys | Paid (cheap, pay per use) |

Keys live **only** in `.env` on your own machine. Never paste a key into
code, into `models.json`, or into a chat message. `.env` is never
committed or shared — the file `.env.example` (blank keys) is the only
template.

## Running it on your Windows PC

Your laptop stays on all the time, so the agent can run continuously —
that is exactly what it is built for. (If the laptop ever sleeps, the
agent pauses with it and resumes when it wakes.)

1. Copy the whole `personal-ai-agent` folder onto the PC (or pull it from
   wherever you keep it).
2. In PowerShell, from inside that folder:

   ```powershell
   .\setup.ps1
   ```

   If PowerShell blocks the script, run this once first:

   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```

   The setup installs Ollama (via winget if available), pulls the local
   models that fit the PC's RAM, creates the Python venv, installs
   dependencies, creates `.env`, registers a Task Scheduler task that
   starts the agent at logon, and schedules the watcher every 6 hours.
3. Open http://localhost:8000 in the browser. Or double-click
   `start-agent.bat` if you ever need to start it by hand.
4. Add your hosted keys to `.env` (see above) and restart the agent —
   Gemini 2.0 Flash becomes the pick for long autonomous work.

### Reaching it from your phone

The server listens on all interfaces, so from any device on the same
Tailscale tailnet open:

```
http://<tailscale-ip>:8000
```

Find the PC's Tailscale IP with `tailscale ip -n 1` in PowerShell (the
setup script also prints it). Nothing is exposed to the public internet
and there is no account system — Tailscale membership is the gate.

## Running it on a Kali Linux VM

Kali is Debian-based, so the **Linux setup path applies unchanged** —
there is nothing Kali-specific to install.

1. Inside the VM, install Tailscale and join your tailnet:

   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```

2. Copy the `personal-ai-agent` folder into the VM (shared folder,
   `scp`, or a USB pass-through — whichever you already use).
3. From inside the folder:

   ```bash
   bash setup.sh
   ```

   This installs Ollama if missing, pulls local models that fit the VM's
   RAM, creates the venv, installs dependencies, copies `.env.example` to
   `.env`, installs the systemd user service (starts at login) and the
   6-hourly watcher in cron.
4. Pull the models you actually want, sized to the VM's RAM. Rough
   needs (the model plus a little working room):

   | Model size | RAM needed | Example |
   |---|---|---|
   | 3B | ~2 GB | `ollama pull llama3.2:3b` |
   | 7B | ~5 GB | `ollama pull mistral:7b` |
   | 9B | ~6 GB | `ollama pull gemma2:9b` |
   | 70B | ~40 GB | **do not pull this on a laptop or a small VM** — use the Groq entry instead |

   Give the VM enough RAM in its settings before pulling a bigger model.
   Running two 7B models at once needs roughly double the RAM, so pull
   what fits and add the rest later.
5. Open the UI from the host machine (or any device on the tailnet) at:

   ```
   http://<vm-tailscale-ip>:8000
   ```

   Find the VM's Tailscale IP with `tailscale ip -n 1` inside the VM.
   Inside the VM itself, http://localhost:8000 works too.
6. Add hosted keys to the VM's `.env` the same way as on the PC if you
   want Gemini / Groq / DeepSeek there too — or skip local models
   entirely on a small VM and use only hosted models, which need almost
   no RAM.

## Quick checklist

- [ ] Setup ran on the machine (`setup.sh` or `setup.ps1`)
- [ ] `http://localhost:8000` loads, `/api/health` returns `{"ok": true}`
- [ ] Local models pulled with `ollama pull <id>` (sized to the RAM)
- [ ] Hosted keys in `.env` (Gemini key from AI Studio is free, no card)
- [ ] Backend restarted after editing `models.json` or `.env`
- [ ] `/api/models` shows the models you want as `"available": true`
- [ ] Tailscale IP noted down for phone / other-device access
