from __future__ import annotations

from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


@dataclass(frozen=True)
class HttpConfig:
    timeout_seconds: int = 20
    retries: int = 2
    user_agent: str = "MyDailyBriefing/1.0"


class HttpClient:
    def __init__(self, config: HttpConfig):
        self.config = config
        self.session = requests.Session()
        retry = Retry(
            total=config.retries,
            connect=config.retries,
            read=config.retries,
            backoff_factor=0.6,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
        )
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.headers.update(
            {
                "User-Agent": config.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/csv;q=0.8,*/*;q=0.5",
            }
        )

    def get(self, url: str) -> requests.Response:
        response = self.session.get(url, timeout=self.config.timeout_seconds)
        response.raise_for_status()
        return response

