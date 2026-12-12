"""Auto-aceptador de peticiones de aprobacion del agente AGY (Gemini CLI / Antigravity) en Herdr.

Por que existe:
Herdr no detecta el prompt de permisos de AGY como estado "blocked", ya que
el manifiesto de Herdr busca patrones en ingles como "requesting permission for:",
mientras que AGY despliega selectores interactivos tipo:
    Allow creation of this file?
    > 1. Yes, allow creation
      2. No, deny creation
    ...
    esc to cancel

o bien (sin "esc to cancel"):
      shift+tab to auto-approve file edits
    Accept this file edit?
    > 1. Yes, accept this change
      2. No, reject this change

Este script monitorea el panel asignado (o detecta automaticamente la sesion de AGY),
analiza la salida reciente de la terminal de Herdr buscando dichos dialogos, y
envia la tecla 'Enter' (seleccionando la opcion predeterminada "1. Yes/Allow/Accept")
de forma segura.

Uso rapido:
    # Auto-detectar agente AGY:
    python agy_auto_accept.py

    # Especificar un panel puntual:
    python agy_auto_accept.py --target w4:p6

    # Listar todos los agentes activos en Herdr:
    python agy_auto_accept.py --list
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime

# Limpieza de secuencias ANSI (colores/formato de terminal)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

# Opcion 1 actualmente seleccionada con cursor (>, ❯, ▸, ›, ●)
OPTION_1_RE = re.compile(
    r"^\s*[>❯▸›●]\s*1\.\s*"
    r"(?:Yes|Allow|Accept|Approve|Run|Proceed|Continue|"
    r"S[ií]|Permitir|Aceptar|Aprobar|Ejecutar|Continuar)\b",
    re.IGNORECASE,
)

# Opcion 2 tipica en dialogos de confirmacion de AGY
OPTION_2_RE = re.compile(
    r"^\s*2\.\s*"
    r"(?:No|Yes|Always|Allow|Deny|Reject|Cancel|Suggest|Skip|Don'?t|Never|Ask|"
    r"S[ií]|Siempre|Permitir|Rechazar|Denegar|Cancelar)\b",
    re.IGNORECASE,
)

# Cualquier opcion numerada secuencial 2..99 del mismo selector
OPTION_NUM_RE = re.compile(r"^\s*([2-9]|[1-9]\d)\.\s+\S")

# Pistas habituales de pie/encabezado de los dialogos interactivos de AGY
PROMPT_HINT_RE = re.compile(
    r"(?:esc to cancel|shift\+tab to auto-approve|enter to (?:confirm|select))",
    re.IGNORECASE,
)

# Ventana al final de la salida para evitar falsos positivos con el historial
TAIL_NON_EMPTY_LINES = 35
MAX_WRAP_LINES_PER_OPTION = 5
MAX_LINES_AFTER_MENU = 6


def log(msg: str) -> None:
    """Imprime un mensaje con timestamp en stdout con flush inmediato."""
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def run_herdr(args: list[str]) -> str | None:
    """Ejecuta un subcomando de herdr y devuelve stdout, o None si falla."""
    try:
        proc = subprocess.run(
            ["herdr", *args],
            capture_output=True,
            text=True,
            timeout=25,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        log("ERROR: El comando 'herdr' no se encuentra en el PATH del sistema.")
        return None
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"ERROR invocando herdr: {exc}")
        return None

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        log(f"herdr {' '.join(args)} fallo (rc={proc.returncode}): {err[:300]}")
        return None
    return proc.stdout


def get_all_agents() -> list[dict]:
    """Obtiene la lista completa de agentes reportados por Herdr."""
    out = run_herdr(["agent", "list"])
    if not out:
        return []
    try:
        data = json.loads(out)
        return (data.get("result") or {}).get("agents", [])
    except json.JSONDecodeError:
        return []


def list_agents_table() -> None:
    """Muestra una tabla con los agentes y paneles activos en Herdr."""
    agents = get_all_agents()
    if not agents:
        print("No se encontraron agentes activos en Herdr o el CLI no respondio.")
        return

    print("\n=== AGENTES ACTIVOS EN HERDR ===")
    print(f"{'PANE ID':<10} {'AGENTE':<12} {'ESTADO':<10} {'FOCO':<6} {'DIR / TITULO'}")
    print("-" * 75)
    for a in agents:
        pane = a.get("pane_id", "-")
        agent_name = a.get("agent", "-")
        status = a.get("agent_status", "-")
        focused = "Si" if a.get("focused") else "No"
        cwd = a.get("cwd") or a.get("terminal_title_stripped") or ""
        print(f"{pane:<10} {agent_name:<12} {status:<10} {focused:<6} {cwd}")
    print("-" * 75 + "\n")


def find_agy_pane() -> str | None:
    """Busca automaticamente el pane_id de un agente 'agy' activo."""
    agents = get_all_agents()
    if not agents:
        return None

    agy_agents = [a for a in agents if a.get("agent") == "agy"]
    if not agy_agents:
        return None

    # Si hay mas de uno, preferir el que tenga el foco
    for a in agy_agents:
        if a.get("focused"):
            return a.get("pane_id")

    return agy_agents[0].get("pane_id")


def read_pane(target: str, lines: int = 50) -> str | None:
    """Lee el texto reciente del panel indicado."""
    return run_herdr(["agent", "read", target, "--source", "recent", "--lines", str(lines)])


def get_agent(target: str) -> dict | None:
    """Consulta los metadatos y estado del agente en el target indicado."""
    out = run_herdr(["agent", "get", target])
    if not out:
        return None
    try:
        data = json.loads(out)
        return (data.get("result") or {}).get("agent")
    except json.JSONDecodeError:
        return None


def strip_ansi(text: str) -> str:
    """Elimina codigos de escape ANSI de la salida de terminal."""
    return ANSI_ESCAPE_RE.sub("", text)


def detect_approval(text: str) -> dict[str, str] | None:
    """Detecta un dialogo interactivo activo de aprobacion de AGY al final de la salida.

    Devuelve un diccionario con 'question', 'option_1' y 'signature' si hay un dialogo
    activo esperando confirmacion, o None en caso contrario.
    """
    cleaned = strip_ansi(text)
    non_empty = [line.rstrip() for line in cleaned.splitlines() if line.strip()]
    if not non_empty:
        return None

    tail = non_empty[-TAIL_NON_EMPTY_LINES:]

    for idx in range(len(tail) - 1, -1, -1):
        if not OPTION_1_RE.search(tail[idx]):
            continue

        following = tail[idx + 1 : idx + 6]
        preceding = tail[max(0, idx - 3) : idx]
        nearby = tail[max(0, idx - 3) : idx + 6]

        has_option_2 = any(OPTION_2_RE.search(line) for line in following)
        has_any_option_2 = any(re.match(r"^\s*2\.\s+\S", line) for line in following)
        has_question = any(line.rstrip().endswith("?") for line in preceding)
        has_hint = any(PROMPT_HINT_RE.search(line) for line in nearby)

        if not (has_option_2 or has_hint or (has_any_option_2 and has_question)):
            continue

        end_idx = idx
        last_num = 1
        for j in range(idx + 1, len(tail)):
            if j - end_idx > MAX_WRAP_LINES_PER_OPTION:
                break
            match = OPTION_NUM_RE.match(tail[j])
            if match and int(match.group(1)) == last_num + 1:
                last_num += 1
                end_idx = j

        if (len(tail) - 1 - end_idx) > MAX_LINES_AFTER_MENU:
            continue

        question = next(
            (line.strip() for line in reversed(preceding) if line.rstrip().endswith("?")),
            preceding[-1].strip() if preceding else "",
        )
        signature = "\n".join(line.strip() for line in tail[max(0, idx - 6) : end_idx + 1])

        return {
            "question": question,
            "option_1": tail[idx].strip(),
            "signature": signature,
        }

    return None


def looks_like_approval(text: str) -> bool:
    """Verifica si el contenido de la pantalla coincide con un dialogo de aprobacion de AGY."""
    return detect_approval(text) is not None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Auto-aceptador de permisos para el agente AGY en Herdr."
    )
    parser.add_argument(
        "--target",
        default="auto",
        help="Pane ID o nombre del agente a vigilar (ej: w4:p6). Por defecto 'auto' para autodetectar.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.5,
        help="Segundos entre cada sondeo de la terminal (por defecto 1.5).",
    )
    parser.add_argument(
        "--retry",
        type=float,
        default=5.0,
        help="Segundos antes de reintentar Enter si el mismo dialogo sigue abierto (0 = desactivar).",
    )
    parser.add_argument(
        "--heartbeat",
        type=float,
        default=60.0,
        help="Segundos entre logs de estado 'sigo vivo' (0 = desactivar).",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Lista todos los agentes y paneles activos en Herdr y sale.",
    )
    args = parser.parse_args()

    if args.list:
        list_agents_table()
        sys.exit(0)

    target = args.target
    if target.lower() == "auto":
        log("Buscando agente AGY activo en Herdr...")
        detected = find_agy_pane()
        if not detected:
            log("No se encontro ningun agente 'agy' activo actualmente.")
            log("Puedes usar --list para ver agentes disponibles o especificar --target <pane_id>.")
            sys.exit(1)
        target = detected
        log(f"Agente AGY detectado automaticamente en panel: {target}")

    log(f"Iniciando vigilancia en '{target}' cada {args.interval:.1f}s. Presiona Ctrl+C para detener.")

    last_signature: str | None = None
    last_sent_at = 0.0
    last_heartbeat = time.monotonic()

    try:
        while True:
            agent = get_agent(target)
            if agent is None:
                # Target sin agente o Herdr temporalmente ocupado
                time.sleep(args.interval * 2)
                continue

            if agent.get("agent") != "agy":
                log(f"Aviso: {target} ahora aloja '{agent.get('agent')}' (se esperaba 'agy'); en pausa...")
                last_signature = None
                last_sent_at = 0.0
                while True:
                    time.sleep(5)
                    agent = get_agent(target)
                    if agent and agent.get("agent") == "agy":
                        log("AGY regreso al panel. Reanudando vigilancia.")
                        break
                continue

            text = read_pane(target) or ""
            approval = detect_approval(text)
            now = time.monotonic()

            if approval is not None:
                sig = approval["signature"]
                is_new_prompt = sig != last_signature
                should_retry = (
                    not is_new_prompt
                    and args.retry > 0
                    and (now - last_sent_at >= args.retry)
                )

                if is_new_prompt or should_retry:
                    reason = "Dialogo detectado" if is_new_prompt else f"Dialogo persistente ({args.retry:.1f}s), reintentando"
                    label = approval["question"] or approval["option_1"]
                    log(
                        f"{reason}: '{label}' | opcion: '{approval['option_1']}' "
                        f"(estado Herdr: {agent.get('agent_status')}). Enviando Enter..."
                    )
                    if run_herdr(["agent", "send-keys", target, "enter"]) is not None:
                        log("Aprobacion enviada exitosamente (Enter).")
                        last_signature = sig
                        last_sent_at = now
            elif last_signature is not None:
                last_signature = None
                last_sent_at = 0.0
                log("Dialogo resuelto. Detector rearmado.")

            if args.heartbeat > 0 and (now - last_heartbeat >= args.heartbeat):
                last_heartbeat = now
                log(
                    f"Heartbeat OK | target: {target} | estado: {agent.get('agent_status')} | "
                    f"dialogo visible: {'SI' if approval else 'NO'}"
                )

            time.sleep(args.interval)

    except KeyboardInterrupt:
        log("Detenido por el usuario (Ctrl+C). Salida limpia.")


if __name__ == "__main__":
    main()
