#!/usr/bin/env bash
# coleta_diaria.sh — coleta o mês corrente (01/MM → hoje) e regenera o dashboard.
#
# Chamado pelo systemd user timer `amazon-inventory-diario.timer`.
#
# Resiliência (2026-12-29): no boot/resume a máquina pode acordar sem DNS/rede
# ("Temporary failure in name resolution", Errno -3). Por isso o script:
#   1. confere a resolução de api.amazon.com (getent hosts) antes de chamar a API;
#   2. re-tenta até 3 vezes com backoff (60s, 120s) quando o erro é transitório
#      de rede/DNS (erros permanentes, ex. 401, abortam na hora com log claro);
#   3. faz APPEND no log com timestamp e rotaciona diario.log > 1 MiB p/ .1.
#
# NOTA: `inventario.py --mensal` sem janela já resolve p/ 1º do mês até hoje
# (mesma regra do resolve_window), então a coleta diária NÃO passa --start/--end.
#
# Overrides usados nos testes (em produção valem os defaults):
#   AMZ_DNS_HOST          host da checagem de DNS   (default: api.amazon.com)
#   AMZ_RETRY_ATTEMPTS    total de tentativas       (default: 3)
#   AMZ_RETRY_BASE_SLEEP  espera base em segundos   (default: 60; dobra, teto 300)
#   AMZ_SKIP_COLLECT=1    só exercita DNS/retry, não roda inventario.py (teste)
set -euo pipefail

cd "$(dirname "$0")"
PY="./.venv/bin/python"
LOG_DIR="$HOME/.local/state/$(basename "$PWD")"
OUT_DIR="."
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/diario.log"

# Rotação simples: preserva uma geração anterior quando o log passa de 1 MiB.
if [[ -f "$LOG" ]] && (( $(stat -c%s "$LOG") > 1048576 )); then
    mv -f "$LOG" "$LOG.1"
fi

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }
log_stream() {  # prefixa cada linha de stdin com timestamp e anexa ao log
    local ts
    ts="$(date '+%Y-%m-%d %H:%M:%S')"
    sed "s/^/[$ts] /" >> "$LOG"
}

DNS_HOST="${AMZ_DNS_HOST:-api.amazon.com}"
ATTEMPTS="${AMZ_RETRY_ATTEMPTS:-3}"
BASE_SLEEP="${AMZ_RETRY_BASE_SLEEP:-60}"

# Erros de rede/DNS que justificam nova tentativa (getaddrinfo, httpx, requests).
TRANSIENT_RE='Temporary failure in name resolution|Name or service not known|Errno -2|Errno -3|Network is unreachable|Connection refused|ConnectError|ConnectTimeout|ReadTimeout|ProxyError|Max retries exceeded|Unable to connect to proxy'

log "=== Início da coleta diária ==="

ok=0
for (( attempt=1; attempt<=ATTEMPTS; attempt++ )); do
    if ! getent hosts "$DNS_HOST" >/dev/null 2>&1; then
        log "Tentativa ${attempt}/${ATTEMPTS}: DNS indisponível (getent hosts ${DNS_HOST} falhou)."
        if (( attempt < ATTEMPTS )); then
            delay=$(( BASE_SLEEP * (1 << (attempt - 1)) ))
            if (( delay > 300 )); then delay=300; fi
            log "Aguardando ${delay}s antes de tentar de novo..."
            sleep "$delay"
        fi
        continue
    fi
    log "Tentativa ${attempt}/${ATTEMPTS}: DNS OK (${DNS_HOST})."

    if [[ "${AMZ_SKIP_COLLECT:-0}" == "1" ]]; then
        log "AMZ_SKIP_COLLECT=1 — pulando inventario.py (modo teste)."
        ok=1
        break
    fi

    tmp_out="$(mktemp)"
    if "$PY" inventario.py --mensal >"$tmp_out" 2>&1; then
        log_stream < "$tmp_out"
        rm -f "$tmp_out"
        ok=1
        break
    else
        rc=$?
    fi
    log_stream < "$tmp_out"
    if grep -Eq "$TRANSIENT_RE" "$tmp_out" && (( attempt < ATTEMPTS )); then
        rm -f "$tmp_out"
        delay=$(( BASE_SLEEP * (1 << (attempt - 1)) ))
        if (( delay > 300 )); then delay=300; fi
        log "Tentativa ${attempt}/${ATTEMPTS} falhou (rc=${rc}): erro transitório de rede — retry em ${delay}s."
        sleep "$delay"
        continue
    fi
    rm -f "$tmp_out"
    log "ERRO: coleta diária falhou (rc=${rc}) na tentativa ${attempt}/${ATTEMPTS} — abortando."
    exit "$rc"
done

if (( ! ok )); then
    log "ERRO: coleta diária abortada — rede/DNS indisponível após ${ATTEMPTS} tentativas (${DNS_HOST})."
    exit 1
fi

if [[ "${AMZ_SKIP_COLLECT:-0}" != "1" ]]; then
    tmp_out="$(mktemp)"
    if "$PY" dashboard.py --out "$OUT_DIR/analytics.html" >"$tmp_out" 2>&1; then
        log_stream < "$tmp_out"
        rm -f "$tmp_out"
    else
        rc=$?
        log_stream < "$tmp_out"
        rm -f "$tmp_out"
        log "ERRO: dashboard.py falhou (rc=${rc}) — coleta concluída, analytics NÃO regenerado."
        exit "$rc"
    fi
fi

log "OK — coleta diária concluída ($(date '+%Y-%m-%d %H:%M'))"
