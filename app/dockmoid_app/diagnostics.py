import getpass
import re
from pathlib import Path


SECRET_ASSIGNMENT = re.compile(
    r'''(?i)((?:\b|(?<=_))(?:password|passwd|token|secret|api[_-]?key|authorization|auth)\b["']?[ \t]*[:=][ \t]*)'''
    r'''(?:(["'])(?:\\.|(?!\2)[^\\\r\n])*\2|[^\s,;}]+)'''
)
AUTH_HEADER = re.compile(r"(?im)(\bauthorization\s*[:=]\s*)(?:Bearer\s+)?[^\r\n]+")
BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
URL_CREDENTIALS = re.compile(r"(://)[^/@\s:]*:[^/@\s]+@")
REMOTE_HOST = re.compile(r"((?:ssh|tcp|https?)://)(?:[^@\s/]+@)?[^:/\s]+", re.IGNORECASE)
IPV4 = re.compile(r"\b(?!127\.)(?:\d{1,3}\.){3}\d{1,3}\b")


def redact_report(text, home=None, user=None):
    result = str(text or "")
    home_path = str(home or Path.home())
    user_name = str(user or getpass.getuser())
    if len(home_path) > 1:
        result = result.replace(home_path, "~")
    result = AUTH_HEADER.sub(r"\1[REDACTED]", result)
    result = BEARER.sub("[REDACTED]", result)
    result = SECRET_ASSIGNMENT.sub(r"\1\2[REDACTED]\2", result)
    result = URL_CREDENTIALS.sub(r"\1[REDACTED]@", result)
    result = REMOTE_HOST.sub(r"\1<host>", result)
    result = IPV4.sub("<ip>", result)
    if len(user_name) > 1:
        result = re.sub(r"\b" + re.escape(user_name) + r"\b", "<user>", result)
    return result


def diagnose(container, inspect_data=None, logs=""):
    state = str(container.get("State", "unknown")).lower()
    findings = []
    if state in {"dead", "restarting"}:
        findings.append("Container is in a failure state; inspect recent logs and exit details.")
    if state == "exited":
        findings.append("Container is stopped. Check the exit code and the final log lines.")
    health = ((inspect_data or {}).get("State") or {}).get("Health") or {}
    health_status = str(health.get("Status", ""))
    if health_status == "unhealthy":
        findings.append("The configured health check is failing.")
    if inspect_data is None:
        findings.append("Diagnosis incomplete. Container inspection was unavailable or invalid.")
    if logs:
        lowered = logs.casefold()
        if any(term in lowered for term in ("permission denied", "connection refused", "out of memory", "no space left")):
            findings.append("Recent logs contain a common startup or resource failure signal; review the matching lines.")
    return findings or ["No immediate failure signal was found in the current state."]
