from http.client import HTTPException
import json
import logging
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PySide6.QtCore import QObject, QRunnable, Signal


class SearchSignals(QObject):
    finished = Signal(object)


class SearchTask(QRunnable):
    def __init__(self, query):
        super().__init__()
        self.query = query
        self.signals = SearchSignals()

    def run(self):
        try:
            reply = self._search()
        except Exception:
            logging.getLogger(__name__).exception("Unexpected Docker Hub search failure")
            reply = ([], "Docker Hub search failed unexpectedly")
        self.signals.finished.emit(reply)

    def _search(self):
        url = "https://hub.docker.com/v2/search/repositories/?" + urlencode({"query": self.query, "page_size": 50})
        request = Request(url, headers={"User-Agent": "Dockmoid/0.1"})
        try:
            with urlopen(request, timeout=12) as response:
                payload = json.load(response)
        except (OSError, HTTPException) as error:
            return [], f"Docker Hub search unavailable: {error}"
        except (json.JSONDecodeError, UnicodeDecodeError):
            return [], "Invalid Docker Hub search response"

        items = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(items, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("repo_name"), str)
            or not item["repo_name"].strip() for item in items
        ):
            return [], "Invalid Docker Hub search response"
        return [{
            "Name": item["repo_name"],
            "Description": item.get("short_description", ""),
            "Stars": str(item.get("star_count", 0)),
            "Pulls": str(item.get("pull_count", "")),
            "Official": "Official" if item.get("is_official") else "",
        } for item in items], ""
