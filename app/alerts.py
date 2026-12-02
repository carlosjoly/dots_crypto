import json
import logging
import re
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests


BRASILIA_TZ = timezone(timedelta(hours=-3))

TIMEFRAME_LABELS = {
    "1m": "1 minuto",
    "3m": "3 minutos",
    "5m": "5 minutos",
    "15m": "15 minutos",
    "30m": "30 minutos",
    "1h": "1 hora",
    "2h": "2 horas",
    "4h": "4 horas",
    "6h": "6 horas",
    "12h": "12 horas",
    "1d": "1 dia",
    "1w": "1 semana",
}

REFERENCE_PATTERNS = {
    "invalidation": re.compile(
        r"(?:invalida(?:ç|c)[ãa]o(?:\s+indicativa)?|stop(?:\s+indicativo)?)\s*:\s*"
        r"([-+]?\d+(?:[.,]\d+)?)",
        re.IGNORECASE,
    ),
    "target": re.compile(
        r"(?:objetivo(?:\s+ilustrativo)?|alvo(?:\s+ilustrativo)?)\s*:\s*"
        r"([-+]?\d+(?:[.,]\d+)?)",
        re.IGNORECASE,
    ),
}


def emit_alert(cfg, alert):
    # Until a strategy has passed the independent out-of-sample approval gate,
    # every outbound alert (including discovery/social alerts) remains research-only.
    alert.setdefault("validation_status", "experimental")
    alert.setdefault("execution_eligible", False)
    root = Path(cfg["_root"])
    path = root / cfg["alerts"]["log_file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    alert["created_at_utc"] = datetime.now(timezone.utc).isoformat()
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(alert, ensure_ascii=False, default=str) + "\n")

    env = cfg["_env"]
    if cfg["alerts"].get("telegram_enabled", True) and env["telegram_bot_token"] and env["telegram_chat_id"]:
        msg = format_message(alert)
        url = f"https://api.telegram.org/bot{env['telegram_bot_token']}/sendMessage"
        response = requests.post(
            url,
            json={
                "chat_id": env["telegram_chat_id"],
                "text": msg,
                "disable_web_page_preview": True,
            },
            timeout=12,
        )
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError("Telegram retornou resposta não JSON.") from None
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            error_code = payload.get("error_code") if isinstance(payload, dict) else None
            description = payload.get("description") if isinstance(payload, dict) else None
            # Telegram descriptions do not contain the bot token, but avoid
            # echoing arbitrary response bodies into the workflow log.
            raise RuntimeError(
                f"Telegram rejeitou sendMessage (error_code={error_code or 'N/D'}; "
                f"description={str(description or 'N/D')[:160]})."
            )
        result = payload.get("result") or {}
        returned_chat = (result.get("chat") or {}).get("id")
        message_id = result.get("message_id")
        chat_matches = str(returned_chat) == str(env["telegram_chat_id"])
        logging.getLogger("dot_cripto.telegram").info(
            "Telegram sendMessage aceito: message_id=%s; chat_id_confere=%s.",
            message_id if message_id is not None else "N/D",
            str(chat_matches).lower(),
        )
        if not chat_matches:
            raise RuntimeError(
                "Telegram aceitou a mensagem, mas o chat_id retornado diverge do destino configurado."
            )
        return {"ok": True, "message_id": message_id, "chat_id_matches": True}


def _number(value, decimals=2, signed=False):
    """Format a numeric value using Brazilian separators without changing stored data."""
    if value is None or value == "":
        return "N/D"
    try:
        number = Decimal(str(value).replace(",", "."))
        if not number.is_finite():
            return "N/D"
        rendered = f"{number:,.{decimals}f}"
        rendered = rendered.replace(",", "_").replace(".", ",").replace("_", ".")
        if signed and number > 0:
            rendered = f"+{rendered}"
        return rendered
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def _time_brasilia(value):
    if not value:
        return "N/D"
    try:
        raw = str(value).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        local = parsed.astimezone(BRASILIA_TZ)
        return local.strftime("%d/%m/%Y às %H:%M:%S (UTC-3)")
    except (ValueError, TypeError, OverflowError):
        return str(value)


def _parse_decimal(value):
    try:
        return Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _extract_reference(reason, pattern):
    match = pattern.search(reason or "")
    if not match:
        return None
    value = _parse_decimal(match.group(1))
    if value is None or not value.is_finite():
        return None
    return value


def _build_reasons(reason, rsi, relative_volume):
    source = str(reason or "").strip()
    source = REFERENCE_PATTERNS["invalidation"].sub("", source)
    source = REFERENCE_PATTERNS["target"].sub("", source)
    source = re.sub(r"\bRSI\s*[:=]\s*[-+]?\d+(?:[.,]\d+)?", "", source, flags=re.IGNORECASE)
    source = re.sub(
        r"(?:volume\s+relativo|vol(?:ume)?\s+rel)\s*(?:[:=]\s*)?[-+]?\d+(?:[.,]\d+)?x?",
        "",
        source,
        flags=re.IGNORECASE,
    )
    source = re.sub(
        r"refer[eê]ncia t[eé]cnica,?\s*n[aã]o recomenda[cç][aã]o",
        "",
        source,
        flags=re.IGNORECASE,
    )
    source = source.replace(";", ".")
    source = re.sub(r"\bSMA\s*20\s*>\s*SMA\s*50\b", "SMA 20 acima da SMA 50", source, flags=re.IGNORECASE)
    # Remove conjunctions left behind after extracting repeated metrics.
    source = re.sub(r"\bcom\s*(?=[,.;]|$)", "", source, flags=re.IGNORECASE)
    source = re.sub(r"\s+([,.;])", r"\1", source)
    source = re.sub(r"([,.;])\s*([,.;])+", r"\1", source)
    source = re.sub(r"\s+", " ", source).strip(" .;,-")
    items = []
    if source:
        items.append(source.rstrip(".") + ".")
    if rsi is not None:
        items.append(f"RSI: {rsi}.")
    if relative_volume is not None:
        items.append(f"Volume relativo: {relative_volume}x.")
    return items or ["Não informado."]


def format_message(alert):
    """Build the approved Telegram layout; raw alert values remain unchanged in JSONL."""
    agent = alert.get("agent") or "Agente não identificado"
    symbol = str(alert.get("symbol") or "N/D")
    if symbol.endswith("USDT") and "/" not in symbol:
        symbol = f"{symbol[:-4]}/USDT"

    raw_timeframe = str(alert.get("timeframe") or "N/D")
    timeframe = TIMEFRAME_LABELS.get(raw_timeframe.lower(), raw_timeframe)
    price = _number(alert.get("price"), 2)
    signal = alert.get("signal") or "Não informado"
    rsi = _number(alert.get("rsi"), 1) if alert.get("rsi") is not None else None
    relative_volume = _number(alert.get("relative_volume"), 2) if alert.get("relative_volume") is not None else None
    reasons = _build_reasons(alert.get("reason"), rsi, relative_volume)

    reason_source = str(alert.get("reason") or "")
    invalidation = _extract_reference(reason_source, REFERENCE_PATTERNS["invalidation"])
    target = _extract_reference(reason_source, REFERENCE_PATTERNS["target"])
    change = _number(alert.get("change_pct"), 3, signed=True)
    atr = _number(alert.get("atr"), 2)
    confidence = alert.get("confidence") or "Não calibrada"
    risk = alert.get("risk_note") or (
        "Sinal preliminar. Verifique custos, liquidez, spread e contexto de mercado."
    )
    candle_time = _time_brasilia(alert.get("candle_time_utc"))

    # Bot B uses a compact Telegram layout; efficacy and approval remain
    # explicitly unavailable until an independent OOS gate is passed.
    if str(agent).startswith("Bot B"):
        change_text = f"{change}%" if alert.get("change_pct") is not None else "N/D"
        return (
            f"DOT CRIPTO | BOT B\n\n"
            f"{symbol} · {raw_timeframe}\n"
            f"SINAL: QUEDA EXPRESSIVA\n"
            f"Variação: {change_text} · Volume: {relative_volume if relative_volume is not None else 'N/A'}x\n"
            f"Preço: US$ {price}\n\n"
            "Calibração: NÃO CALIBRADA\n"
            "Eficácia: N/A (não comprovada)\n"
            "Aprovação: NÃO APROVADA\n\n"
            "Informativo. Não é recomendação nem ordem de venda."
        )

    # Bots D and E use the same compact, research-only Telegram format as Bot B.
    # Bot E retains indicative invalidation/target references, never as approved orders.
    if str(agent).startswith(("Bot D", "Bot E")):
        change_text = f"{change}%" if alert.get("change_pct") is not None else "N/D"
        volume_text = relative_volume if relative_volume is not None else "N/A"
        compact = (
            f"DOT CRIPTO | {str(agent).upper()}\\n\\n"
            f"{symbol} · {raw_timeframe}\\n"
            f"SINAL: {str(signal).upper()}\\n"
            f"Variação: {change_text} · Volume: {volume_text}x\\n"
            f"Preço: US$ {price}\\n"
        )
        if str(agent).startswith("Bot E"):
            invalidation_text = _number(invalidation, 2) if invalidation is not None else "N/D"
            target_text = _number(target, 2) if target is not None else "N/D"
            compact += (
                f"Invalidação (indicativa): US$ {invalidation_text}\\n"
                f"Objetivo (ilustrativo): US$ {target_text}\\n"
            )
        return (
            compact + "\\n"
            "Calibração: NÃO CALIBRADA\\n"
            "Eficácia: N/A (não comprovada)\\n"
            "Aprovação: NÃO APROVADA\\n\\n"
            "Informativo. Não é recomendação nem ordem de operação."
        )

    reason_lines = "\n".join(f"- {item}" for item in reasons)
    validation_status_line = (
        "STATUS: EXPERIMENTAL — NÃO APROVADO PARA EXECUÇÃO."
        if alert.get("validation_status") != "approved"
        or alert.get("execution_eligible") is not True else ""
    )
    validation_status_block = f"{validation_status_line}\n\n" if validation_status_line else ""
    reference_lines = []
    if invalidation is not None:
        reference_lines.append(f"- Invalidação: US$ {_number(invalidation, 2)}.")
    if target is not None:
        reference_lines.append(f"- Objetivo ilustrativo: US$ {_number(target, 2)}.")
    if alert.get("change_pct") is not None:
        reference_lines.append(f"- Variação: {change}%.")
    if alert.get("atr") is not None:
        reference_lines.append(f"- ATR: {atr}.")
    if alert.get("spread_pct") is not None:
        reference_lines.append(f"- Spread observado: {_number(alert['spread_pct'], 5)}%.")
    if alert.get("best_bid") is not None and alert.get("best_ask") is not None:
        reference_lines.append(
            f"- Melhor bid/ask na coleta: US$ {_number(alert['best_bid'], 8)} / US$ {_number(alert['best_ask'], 8)}."
        )
    if alert.get("market_filter_max_spread_pct") is not None:
        reference_lines.append(
            f"- Limite do filtro de spread: {_number(alert['market_filter_max_spread_pct'], 5)}%."
        )
    if alert.get("market_filter_snapshot_utc"):
        reference_lines.append(
            f"- Horário do snapshot de spread: {_time_brasilia(alert['market_filter_snapshot_utc'])}."
        )
    if not reference_lines:
        reference_lines.append("- Não aplicável ou não informado.")

    extra_lines = []
    if alert.get("chain_id"):
        extra_lines.append(f"Rede/Chain ID: {alert.get('network', 'EVM')} / {alert['chain_id']}")
    if alert.get("token_address"):
        extra_lines.append(f"Contrato: {alert['token_address']}")
    if alert.get("pool_url"):
        extra_lines.append(f"Pool: {alert['pool_url']}")
    elif alert.get("pool_id"):
        extra_lines.append(
            f"ID do pool GeckoTerminal (endereço não disponível): {alert['pool_id']}"
        )
    if alert.get("liquidity_usd") is not None:
        extra_lines.append(f"Liquidez observada: US$ {_number(alert['liquidity_usd'], 2)}")
    if alert.get("volume_24h_usd") is not None:
        extra_lines.append(f"Volume 24h: US$ {_number(alert['volume_24h_usd'], 2)}")
    if alert.get("discovery_status"):
        extra_lines.append(f"Status do pool: {alert['discovery_status']}")
    if alert.get("goplus_status"):
        extra_lines.append(f"Triagem GoPlus: {alert['goplus_status']}")
    if alert.get("source_freshness_status"):
        extra_lines.append(f"Frescor da métrica social: {alert['source_freshness_status']}")
    if alert.get("source_updated_at"):
        extra_lines.append(f"Atualização informada pela fonte: {_time_brasilia(alert['source_updated_at'])}")
    if alert.get("social_contributors") is not None:
        extra_lines.append(f"Contribuidores sociais: {_number(alert['social_contributors'], 0)}")
    if alert.get("spam") is not None:
        extra_lines.append(f"Indicador de spam: {alert['spam']}")
    if alert.get("bot_ratio_pct") is not None:
        extra_lines.append(f"Proporção estimada de bots: {_number(alert['bot_ratio_pct'], 2)}%")

    extra_section = ""
    if extra_lines:
        extra_section = "\n\nDados do lançamento:\n" + "\n".join(f"- {line}" for line in extra_lines)

    return (
        f"DOT CRIPTO | {str(agent).upper()}\n\n"
        f"Ativo: {symbol}\n"
        f"Período: {timeframe}\n"
        f"Preço de referência: US$ {price}\n\n"
        f"SINAL: {str(signal).upper()}\n\n"
        f"Motivos:\n{reason_lines}\n\n"
        f"Referências técnicas:\n{chr(10).join(reference_lines)}"
        f"{extra_section}\n\n"
        f"CONFIANÇA: {confidence}.\n"
        f"{validation_status_block}"
        f"RISCO: {risk}\n\n"
        f"Horário da coleta: {candle_time}.\n\n"
        "Alerta exclusivamente informativo. Não constitui recomendação de investimento, "
        "não executa ordens e não garante resultados."
    )
