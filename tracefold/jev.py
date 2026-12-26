"""Opt-in semantic gate. No endpoint calls unless you pass a Jev instance to Runtime."""

import json
from http.client import HTTPSConnection


class Jev:
    def __init__(self, api_key, model="jev-latest", timeout=4):
        if not api_key:
            raise ValueError("a TypeSafe API key is required")
        self.key = api_key
        self.model = model
        self.timeout = timeout

    @staticmethod
    def payload(query, options, model="jev-latest"):
        return {
            "state": query,
            "model": model,
            "questions": {
                "route": {
                    "type": "choice",
                    "instructions": "Which one read-only workflow completely covers the user's request? Choose none if uncertain or multiple intents are present.",
                    "criteria": options,
                }
            },
        }

    @staticmethod
    def decode(payload, options):
        answer = payload["answers"]["route"]
        if answer["type"] != "choice" or answer["choice"] not in options:
            raise ValueError("invalid choice")
        return answer["choice"], answer["confidence"]

    def __call__(self, query, options):
        connection = HTTPSConnection("api.typesafe.ai", timeout=self.timeout)
        try:
            connection.request(
                "POST",
                "/v1/systemone",
                json.dumps(self.payload(query, options, self.model)),
                {"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
            )
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"TypeSafe status {response.status}")
            return self.decode(json.loads(response.read(1048576)), options)
        finally:
            connection.close()
