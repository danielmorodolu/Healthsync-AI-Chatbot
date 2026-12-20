# HealthSync AI Chatbot

A Flask web app that walks a user through a symptom interview and gives a triage recommendation (from "manage at home" up to "call 999"). It combines the [Infermedica](https://developer.infermedica.com/) medical engine with the user's own Fitbit data and manually entered readings.

Built as my final-year Computer Science project at Teesside University (2025).

> **Not medical advice.** HealthSync is a student project. It is not a medical device, it is not clinically validated, and it must not be used to make real health decisions. In an emergency, call 999 (UK) or your local emergency number.

## What it does

- **Symptom interview.** The user describes how they feel in plain English. Infermedica's `/parse` endpoint turns that into coded symptoms, then `/diagnosis` asks adaptive follow-up questions (yes/no, pick one, or tick all that apply).
- **Triage.** When the interview has enough information, `/triage` returns one of Infermedica's five levels. The app shows a clear next step for each, with emergency levels shown in red.
- **Fitbit integration.** Users can sign in with Fitbit (OAuth 2.0 with PKCE). The chat shows resting heart rate and SpO2. A dashboard shows activity, sleep, heart-rate zones, weight and water.
- **Manual readings.** Temperature and blood pressure entered by the user become interview evidence (for example, 38.6 °C adds "fever, 38–40 °C").
- **Fallbacks for vague input.** If Infermedica can't parse a message, an OpenAI model suggests likely symptom terms. These are matched against Infermedica's `/search` endpoint and a cached list of 1,700+ symptom names.
- **Auth0 sign-in** for users without a Fitbit.

## How it works

```
Browser ──► Flask routes ──► NLP layer ──► Infermedica /parse, /search
                │                 └──────► OpenAI (fallback only)
                ├──► Interview loop ──► Infermedica /diagnosis ──► /triage
                ├──► Fitbit client (token refresh, rate-limit handling)
                └──► Per-user session store (server side)
```

| Folder | What's in it |
|---|---|
| `app.py` | App setup, page routes, health data and profile endpoints |
| `chatbot/` | Interview logic (`routes.py`), Infermedica client, NLP fallbacks, OpenAI wrapper, session store, settings |
| `auth/` | Fitbit and Auth0 sign-in, `login_required` |
| `fitbit/` | Fitbit Web API client |
| `utils/` | Symptom list loading |
| `templates/`, `static/` | Pages, styles and front-end scripts |
| `tests/` | Pytest suite. All external APIs are mocked, so no keys are needed |
| `docs/figures/` | Charts used in the project report |

## Running it locally

You'll need Python 3.11 or newer, plus developer accounts for Infermedica, Fitbit, Auth0 and OpenAI.

```bash
git clone https://github.com/danielmorodolu/Healthsync-AI-Chatbot.git
cd Healthsync-AI-Chatbot
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then fill in your own keys
python app.py
```

Open <http://127.0.0.1:5000>.

### Settings

All settings come from environment variables (or a `.env` file). `.env.example` lists them all.

| Variable | Needed | What it's for |
|---|---|---|
| `FLASK_SECRET_KEY` | Yes | Signs the session cookie. Use a long random string |
| `INFERMEDICA_APP_ID`, `INFERMEDICA_APP_KEY` | Yes | Infermedica API |
| `FITBIT_CLIENT_ID`, `FITBIT_CLIENT_SECRET` | Yes | Fitbit sign-in and data |
| `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`, `AUTH0_CLIENT_SECRET` | Yes | Auth0 sign-in |
| `OPENAI_API_KEY` | No | Turns on the OpenAI fallbacks and Fitbit insights. The app still works without it |
| `OPENAI_MODEL` | No | Defaults to `gpt-5.6-terra` |
| `ENVIRONMENT` | No | `production` switches to the Render callback URLs and secure cookies |
| `AUTH0_CALLBACK_URL`, `FITBIT_REDIRECT_URI` | No | Override the default callback URLs |
| `LOG_LEVEL` | No | Defaults to `INFO` |

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests cover the interview flow, triage messages for all five levels, how readings become evidence, user isolation between accounts, sign-in checks, Fitbit token refresh and the symptom lookups.

## Deployment

The app runs on [Render](https://render.com) as a Python web service:

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `gunicorn --bind 0.0.0.0:$PORT app:app`
- **Environment:** the variables above, with `ENVIRONMENT=production`

## Known limitations

- Interview sessions are stored on the server's disk. On a free Render instance they're lost on every restart, so a real deployment would need a database.
- Infermedica's model expects biological sex as male or female, and the app is limited to adults (18+).
- The OpenAI fallback can suggest the wrong symptom. Every suggestion is checked against Infermedica's own symptom list before it's used, but the step is still a weak point.
- There has been no clinical evaluation of the triage results.

## Licence

[MIT](LICENSE) © 2025 Daniel Morodolu
