# Agents README

This file contains quick run/playbook examples and sample webhook payloads for the agent implementations in `agents/`.

## Run examples

Install deps:

```bash
pip install -r requirements.txt
```

Run Vapi agent:

```bash
export VAPI_API_KEY="sk-..."
python -m agents.transcript_agent_vapi.agent
```

Run Hume agent:

```bash
export HUME_API_KEY="sk-..."
python -m agents.transcript_agent_hume.agent
```

Notes:

- Ensure the backend is running if the agent expects to POST or fetch webhook data: `python server.py` (port 8080).
- Agents use placeholder API keys; set real keys via environment variables or adapt the agent code to load a `.env` file.
- Logs are printed at DEBUG level by default — check the terminal for detailed traces.

## Minimal webhook payload (example)

POST this JSON to `http://localhost:8080/webhook` for local testing:

```json
{
  "sid": "SMxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "from": "+15551234567",
  "to": "+15557654321",
  "body": "There is a car accident at 5th and Main, two people injured",
  "timestamp": "2026-03-23T12:34:56Z"
}
```

## Troubleshooting

- If you get authentication errors, verify the environment variable is exported in the same shell session where you run the agent.
- If requests fail, ensure `server.py` is reachable and not blocked by a local firewall or proxy.
