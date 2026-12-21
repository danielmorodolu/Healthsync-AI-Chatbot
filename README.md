# HealthSync AI Chatbot

A Flask web app that walks a user through a symptom interview and gives a triage recommendation (from "manage at home" up to "call 999"). It uses the [Infermedica](https://developer.infermedica.com/) medical engine, plus temperature and blood pressure readings the user enters.

Built as my final-year Computer Science project at Teesside University (2025).

> **Not medical advice.** HealthSync is a student project. It is not a medical device, it is not clinically validated, and it must not be used to make real health decisions. In an emergency, call 999 (UK) or your local emergency number.

## What it does

- **Symptom interview.** The user describes how they feel in plain English. Infermedica's `/parse` endpoint turns that into coded symptoms, then `/diagnosis` asks adaptive follow-up questions (yes/no, pick one, or tick all that apply).
- **Triage.** When the interview has enough information, `/triage` returns one of Infermedica's five levels. The app shows a clear next step for each, with emergency levels shown in red.
- **Manual readings.** Temperature and blood pressure entered by the user become interview evidence (for example, 38.6 °C adds "fever, 38–40 °C").
- **Fallbacks for vague input.** If Infermedica can't parse a message, an OpenAI model suggests likely symptom terms. These are matched against Infermedica's `/search` endpoint and a cached list of 1,700+ symptom names.
- **Sign-in with Auth0.**
- **Fitbit integration (proof of concept, no longer available).** Users could sign in with Fitbit (OAuth 2.0 with PKCE). The chat showed resting heart rate and SpO2, and a dashboard showed activity, sleep, heart-rate zones, weight and water. Google switched off the Fitbit Web API in November 2026 and replaced it with the Google Health API, so this can no longer connect to real Fitbit accounts. The code, sign-in flow and tests are kept as a proof of concept, and the button on the sign-in page is greyed out.

## Screenshots

Taken from the app running locally with **sample data**. The Fitbit screens can't be reproduced live any more, because the Fitbit Web API has been switched off.

| Symptom interview | Emergency result |
|---|---|
| ![Chat asking a follow-up question](docs/screenshots/chat-question.png) | ![Emergency triage shown in red, leading with "Call 999"](docs/screenshots/chat-emergency.png) |

| Smartwatch readings in the chat (Fitbit) | Health dashboard (Fitbit) |
|---|---|
| ![Chat header showing SpO2 and resting heart rate](docs/screenshots/chat-watch-readings.png) | ![Dashboard with heart-rate zones, steps and distance](docs/screenshots/health-dashboard.png) |

| AI insights from watch data (Fitbit) | On a phone |
|---|---|
| ![Insights page turning SpO2 and heart rate into tips](docs/screenshots/fitbit-insights.png) | ![Emergency result on a phone](docs/screenshots/phone-emergency.png) |

## How it works

```
Browser ──► Flask routes ──► NLP layer ──► Infermedica /parse, /search
                │                 └──────► OpenAI (fallback only)
                ├──► Interview loop ──► Infermedica /diagnosis ──► /triage
                ├──► Fitbit client (proof of concept, see above)
                └──► Per-user session store (server side)
```

| Folder | What's in it |
|---|---|
| `app.py` | App setup, page routes, health data and profile endpoints |
| `chatbot/` | Interview logic (`routes.py`), Infermedica client, NLP fallbacks, OpenAI wrapper, session store, settings |
| `auth/` | Fitbit and Auth0 sign-in, `login_required` |
| `fitbit/` | Fitbit Web API client (proof of concept) |
| `utils/` | Symptom list loading |
| `templates/`, `static/` | Pages, styles and front-end scripts |
| `tests/` | Pytest suite. All external APIs are mocked, so no keys are needed |
| `docs/figures/` | Charts used in the project report |

## Running it locally

You'll need Python 3.11 or newer and developer accounts for Infermedica and Auth0. An OpenAI account is optional.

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
| `FITBIT_CLIENT_ID`, `FITBIT_CLIENT_SECRET`, `FITBIT_ENABLED` | No | Fitbit proof of concept. Sign-in stays off unless `FITBIT_ENABLED=true` |
| `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`, `AUTH0_CLIENT_SECRET` | Yes | Auth0 sign-in |
| `OPENAI_API_KEY` | No | Turns on the OpenAI fallback for vague symptoms. The app still works without it |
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
- **Environment:** the variables above, with `ENVIRONMENT=production`. If the install step fails, set `PYTHON_VERSION=3.12`

## Known limitations

- Interview sessions are stored on the server's disk. On a free Render instance they're lost on every restart, so a real deployment would need a database.
- Infermedica's model expects biological sex as male or female, and the app is limited to adults (18+).
- The OpenAI fallback can suggest the wrong symptom. Every suggestion is checked against Infermedica's own symptom list before it's used, but the step is still a weak point.
- There has been no clinical evaluation of the triage results.

## Licence

[MIT](LICENSE) © 2025 Daniel Morodolu
