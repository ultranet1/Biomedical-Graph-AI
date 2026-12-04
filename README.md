# Biomedical Graph AI

A clinical Q&A agent over a Neo4j graph of patients, diseases, drugs, treatments and symptoms.
Django backend, React frontend, and a small local model (qwen2.5:3b via Ollama).

The patients are synthetic and the drug facts are simplified. Don't use it for real clinical decisions.

![Frontend UI](images/2_answer.png)

![Frontend UI 2](images/4_explore.png)


## Run

```bash
./setup.sh          # needs Docker; add --gpu for an NVIDIA GPU, --model llama3.2:3b to switch models
```

Then open http://localhost:8080. Stop with `./setup.sh --down`; reload the data with `./setup.sh --reset`.

## How it works

The model never writes Cypher. It picks from ten read-only query tools (patient profile, medication
safety check, treatment options, drug interactions, and so on) in `backend/clinical/graph/queries.py`.
If it doesn't call a tool, or the model is down, a keyword router picks the tools instead. The answer
is written only from what the queries returned, and the UI shows those queries and the graph behind it.

Graph data lives in `backend/clinical/seed_data/clinical_kg.json`. To load your own file in the same
format, run `python manage.py seed_graph --file yours.json --reset`.

## Development

```bash
docker compose up -d neo4j ollama
cd backend && pip install -r requirements.txt && DJANGO_DEBUG=true python manage.py runserver
cd frontend && npm install && npm run dev          # http://localhost:5173
cd backend && DJANGO_DEBUG=true python manage.py test clinical
```

The backend reads its settings from the environment (see `.env.example`), so for local runs export
`NEO4J_PASSWORD` from your `.env` first.

## License

Apache-2.0. Based on a template by Neo4j.
