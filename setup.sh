#!/usr/bin/env bash
# Usage: ./setup.sh [--gpu] [--model NAME] [--skip-model] [--reset] [--down]
set -euo pipefail
cd "$(dirname "$0")"

GPU=0; MODEL=""; SKIP_MODEL=0; RESET=0; DOWN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpu) GPU=1 ;;
    --model) MODEL="$2"; shift ;;
    --skip-model) SKIP_MODEL=1 ;;
    --reset) RESET=1 ;;
    --down) DOWN=1 ;;
    *) echo "unknown option: $1"; sed -n 2p "$0"; exit 1 ;;
  esac
  shift
done

docker info >/dev/null 2>&1 || { echo "Docker is not running (or needs sudo)."; exit 1; }
COMPOSE="docker compose -f docker-compose.yml"
[[ $GPU -eq 1 ]] && COMPOSE="$COMPOSE -f docker-compose.gpu.yml"

if [[ $DOWN -eq 1 ]]; then
  [[ -f .env ]] || export NEO4J_PASSWORD=unused  # compose wants it even to stop
  $COMPOSE down
  exit 0
fi

set_env() {
  if grep -q "^$1=" .env; then sed -i.bak "s|^$1=.*|$1=$2|" .env && rm -f .env.bak; else echo "$1=$2" >> .env; fi
}

# first run: create .env with random secrets
[[ -f .env ]] || cp .env.example .env
grep -q "^NEO4J_PASSWORD=." .env || set_env NEO4J_PASSWORD "$(openssl rand -hex 12)"
grep -q "^DJANGO_SECRET_KEY=." .env || set_env DJANGO_SECRET_KEY "$(openssl rand -hex 32)"
[[ -n "$MODEL" ]] && set_env LLM_MODEL "$MODEL"
set -a; . ./.env; set +a

wait_healthy() {
  local id; id="$($COMPOSE ps -q "$1")"
  for _ in $(seq 100); do
    [[ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" == "healthy" ]] && return 0
    sleep 3
  done
  $COMPOSE logs --tail 40 "$1"; echo "$1 did not become healthy"; exit 1
}

echo "Starting containers..."
$COMPOSE up -d --build
wait_healthy neo4j

if [[ $SKIP_MODEL -eq 0 && -n "${LLM_MODEL:-}" ]]; then
  echo "Pulling $LLM_MODEL (first run downloads a couple of GB)..."
  wait_healthy ollama
  $COMPOSE exec -T ollama ollama pull "$LLM_MODEL"
fi

wait_healthy backend
if [[ $RESET -eq 1 ]]; then
  $COMPOSE exec -T backend python manage.py seed_graph --reset
fi
$COMPOSE exec -T backend python manage.py check_graph

echo
echo "Ready: http://localhost:${WEB_PORT:-8080}"
echo "Neo4j Browser: http://localhost:7474 (user neo4j, password in .env)"
