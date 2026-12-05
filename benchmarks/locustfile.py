"""Run a fixed-arrival invoice benchmark with Locust's HTTP client."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from math import ceil
from pathlib import Path
from time import perf_counter, time

import gevent
from locust import HttpUser, __version__ as locust_version, task
from locust.env import Environment
from locust.exception import StopUser

COMPANIES = 20
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def distribution(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "p50Ms": round(ordered[ceil(len(ordered) * 0.50) - 1], 2) if ordered else None,
        "p95Ms": round(ordered[ceil(len(ordered) * 0.95) - 1], 2) if ordered else None,
    }


class InvalidResponse(Exception):
    pass


class InvoiceUser(HttpUser):
    def on_start(self):
        self.config = self.environment.benchmark_config
        self.counts = Counter()
        self.samples = defaultdict(list)
        self.errors = {"list": Counter(), "export": Counter()}
        self.finished_at = []
        self.dispatch_lag = []
        self.flows = []

    def request(self, method, path, name, expected, deadline, *, xlsx=False):
        remaining = deadline - perf_counter()
        if remaining <= 0:
            raise InvalidResponse("Client deadline exceeded")
        with self.client.request(
            method, path, name=name, timeout=remaining, catch_response=True
        ) as response:
            if response.status_code != expected:
                reason = f"HTTP {response.status_code}" if response.status_code else "HTTP transport error"
                response.failure(reason)
                raise InvalidResponse(reason)
            if xlsx:
                content_type = response.headers.get("Content-Type", "").split(";")[0]
                if content_type != XLSX_TYPE or not response.content.startswith(b"PK\x03\x04"):
                    response.failure("Invalid XLSX response")
                    raise InvalidResponse("Invalid XLSX response")
                return None
            try:
                return response.json()
            except ValueError as error:
                response.failure("Invalid JSON response")
                raise InvalidResponse("Invalid JSON response") from error

    def list_invoices(self, company, start, deadline):
        response = self.request("GET", f"/companies/{company}/invoices", "List invoices", 200, deadline)
        if perf_counter() > deadline:
            raise InvalidResponse("Client deadline exceeded")
        if not isinstance(response, list) or len(response) != 20:
            raise InvalidResponse("Expected 20 invoices")
        self.samples["list"].append((perf_counter() - start) * 1000)

    def download(self, path, name, start, deadline):
        self.request("GET", path, name, 200, deadline, xlsx=True)
        if perf_counter() > deadline:
            raise InvalidResponse("Client deadline exceeded")
        self.samples["delivery"].append((perf_counter() - start) * 1000)

    def observe_job(self, status_url):
        while perf_counter() < self.observe_until:
            try:
                status = self.request("GET", status_url, "Job status", 200,
                                      min(self.observe_until, perf_counter() + 10))
            except InvalidResponse:
                status = None
            if isinstance(status, dict) and status.get("state") in {"completed", "failed"}:
                self.counts[status["state"]] += 1
                finished_at = status.get("finishedAt")
                if isinstance(finished_at, (int, float)):
                    self.finished_at.append(finished_at)
                for source, target in (("queueWaitMs", "queueWait"), ("readyMs", "ready")):
                    value = status.get(source)
                    if isinstance(value, (int, float)):
                        self.samples[target].append(value)
                return status
            gevent.sleep(min(self.config.poll_ms / 1000, max(0, self.observe_until - perf_counter())))
        raise InvalidResponse("Worker terminal state was not observed")

    def export_invoices(self, company, start, deadline):
        if self.config.mode == "direct":
            self.download(f"/companies/{company}/invoices/export", "Direct XLSX", start, deadline)
            return
        response = self.request("POST", f"/companies/{company}/invoice-exports", "Accept export", 202, deadline)
        status_url = response.get("statusUrl") if isinstance(response, dict) else None
        if not isinstance(status_url, str) or not status_url.startswith("/invoice-exports/"):
            raise InvalidResponse("Missing job status URL")
        self.counts["accepted"] += 1
        self.samples["accepted"].append((perf_counter() - start) * 1000)
        status = self.observe_job(status_url)
        if perf_counter() >= deadline:
            raise InvalidResponse("Client deadline exceeded")
        if status["state"] == "failed":
            raise InvalidResponse("Worker job failed")
        download_url = status.get("downloadUrl")
        if not isinstance(download_url, str) or download_url != status_url + "/file":
            raise InvalidResponse("Missing job download URL")
        self.download(download_url, "Download queued XLSX", start, deadline)

    def run_flow(self, kind, company, scheduled_at):
        start = perf_counter()
        self.dispatch_lag.append(max(0, (start - scheduled_at) * 1000))
        self.counts[kind] += 1
        action = self.list_invoices if kind == "list" else self.export_invoices
        try:
            action(company, start, start + self.config.client_timeout)
        except InvalidResponse as error:
            self.errors[kind][str(error)] += 1

    def send_wave(self, kind, rate, wave_start):
        for index in range(rate * self.config.seconds):
            scheduled_at = wave_start + index / rate
            gevent.sleep(max(0, scheduled_at - perf_counter()))
            flow = gevent.spawn(self.run_flow, kind, index % COMPANIES + 1, scheduled_at)
            self.flows.append(flow)

    @task
    def benchmark(self):
        config = self.config
        wave_start = perf_counter()
        wave_end = wave_start + config.seconds
        wave_end_epoch_ms = (time() + config.seconds) * 1000
        self.observe_until = wave_end + config.drain_timeout
        schedules = [
            gevent.spawn(self.send_wave, "list", config.lists_per_second, wave_start),
            gevent.spawn(self.send_wave, "export", config.exports_per_second, wave_start),
        ]
        gevent.joinall(schedules, raise_error=True)
        gevent.sleep(max(0, wave_end - perf_counter()))
        gevent.joinall(self.flows, raise_error=True)
        self.environment.benchmark_result = self.result(wave_end_epoch_ms)
        gevent.spawn(self.environment.runner.quit)
        raise StopUser()

    def result(self, wave_end_epoch_ms):
        config = self.config
        queued = config.mode == "queued"
        accepted = self.counts["accepted"]
        terminal = self.counts["completed"] + self.counts["failed"]
        drain_ms = None
        if queued and self.finished_at and accepted == self.counts["export"] == terminal == len(self.finished_at):
            drain_ms = round(max(0, max(self.finished_at) - wave_end_epoch_ms), 2)
        flow_counts = {
            kind: {
                "attempted": self.counts[kind],
                "successful": len(self.samples["list" if kind == "list" else "delivery"]),
                "failed": self.errors[kind].total(),
                "errorRate": round(self.errors[kind].total() / self.counts[kind], 6),
                "errors": dict(self.errors[kind]),
            }
            for kind in ("list", "export")
        }
        http_stats = {
            f"{method} {name}": {
                "requests": entry.num_requests,
                "failures": entry.num_failures,
                "p95Ms": entry.get_response_time_percentile(0.95),
            }
            for (name, method), entry in sorted(self.environment.stats.entries.items())
        }
        return {
            "recordedAt": datetime.now(timezone.utc).isoformat(),
            "locustVersion": locust_version,
            "config": {
                "mode": config.mode, "workers": config.workers, "seconds": config.seconds,
                "exportsPerSecond": config.exports_per_second, "listsPerSecond": config.lists_per_second,
                "pollMs": config.poll_ms, "clientTimeoutSeconds": config.client_timeout,
                "drainTimeoutSeconds": config.drain_timeout, "companies": COMPANIES,
            },
            "flows": flow_counts,
            "worker": {
                "accepted": accepted,
                "completed": self.counts["completed"],
                "failed": self.counts["failed"],
                "unresolved": accepted - terminal,
                "drainAfterWaveMs": drain_ms,
            } if queued else None,
            "timings": {key: distribution(self.samples[key]) for key in ("list", "accepted", "queueWait", "ready", "delivery")},
            "dispatchLag": distribution(self.dispatch_lag),
            "http": http_stats,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["direct", "queued"])
    parser.add_argument("--workers", required=True, type=int, choices=[0, 1, 2])
    parser.add_argument("--host", default="http://127.0.0.1:3000")
    parser.add_argument("--seconds", type=positive, default=15)
    parser.add_argument("--exports-per-second", type=positive, default=5)
    parser.add_argument("--lists-per-second", type=positive, default=20)
    parser.add_argument("--poll-ms", type=positive, default=250)
    parser.add_argument("--client-timeout", type=positive, default=180)
    parser.add_argument("--drain-timeout", type=positive, default=240)
    parser.add_argument("--output", type=Path, required=True)
    config = parser.parse_args()
    if (config.mode == "direct") != (config.workers == 0):
        parser.error("direct mode requires zero workers and queued mode requires one or two workers")
    if config.drain_timeout < config.client_timeout:
        parser.error("the drain deadline must cover the client timeout")

    environment = Environment(user_classes=[InvoiceUser], host=config.host)
    environment.benchmark_config = config
    runner = environment.create_local_runner()
    runner.start(user_count=1, spawn_rate=1)
    runner.greenlet.join(timeout=config.seconds + config.drain_timeout + 15)
    result = getattr(environment, "benchmark_result", None)
    if result is None:
        runner.quit()
        raise SystemExit("Locust did not produce a benchmark report")
    config.output.parent.mkdir(parents=True, exist_ok=True)
    config.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(config.output)


if __name__ == "__main__":
    main()
