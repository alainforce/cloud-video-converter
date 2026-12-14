"""
Change the number of running workers.

The benchmark doesn't care WHERE the workers run. It only calls scale_to(4).
There is one class per place, with the same methods:
  - DockerScaler: containers on this computer (docker compose)
  - EcsScaler:    containers on AWS (ECS Fargate)
"""

import os
import platform
import subprocess
import time
from pathlib import Path

import boto3
import psutil

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# After the containers are running, give Python a moment to start inside them
SETTLE_SECONDS = 5

# Our AWS account may run this many Fargate vCPUs at the same time
# (Service Quotas > AWS Fargate > On-Demand vCPU resource count)
FARGATE_VCPU_QUOTA = 30


class DockerScaler:
    """Run the workers on this computer with docker compose."""

    def __init__(self, worker_cpus: float):
        # docker-compose.yml reads WORKER_CPUS (0 means no limit)
        self._worker_cpus = worker_cpus
        self._environment = {**os.environ, "WORKER_CPUS": str(worker_cpus)}

    def _compose(self, *arguments: str) -> str:
        result = subprocess.run(["docker", "compose", *arguments], cwd=PROJECT_ROOT,
                                env=self._environment, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"docker compose failed:\n{result.stderr}")
        return result.stdout

    def check_capacity(self, max_workers: int) -> None:
        """Refuse to start more workers than the computer has CPUs for."""
        docker_cpus = self.describe()["docker_cpus"]
        if max_workers * self._worker_cpus > docker_cpus:
            raise RuntimeError(f"{max_workers} workers need more than the {docker_cpus} CPUs of Docker")

    def scale_to(self, count: int) -> None:
        # Back to zero first, so every run starts with fresh, identical workers
        self._compose("up", "-d", "--no-deps", "--scale", "worker=0", "worker")
        if count == 0:
            return
        self._compose("up", "-d", "--no-deps", "--scale", f"worker={count}", "worker")
        running = len(self._compose("ps", "-q", "--status", "running", "worker").split())
        if running != count:
            raise RuntimeError(f"Expected {count} workers, but {running} are running")
        time.sleep(SETTLE_SECONDS)

    def describe(self) -> dict:
        """Return facts about the machine, to save next to the results."""
        docker_cpus = subprocess.run(["docker", "info", "--format", "{{.NCPU}}"],
                                     capture_output=True, text=True, check=True).stdout.strip()
        return {
            "target": "local (docker compose)",
            "processor": platform.processor(),
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
            "docker_cpus": int(docker_cpus),
            "cpus_per_worker": self._worker_cpus or "no limit",
        }

    def finish(self) -> None:
        """Go back to one normal worker."""
        self._environment["WORKER_CPUS"] = "0"
        self.scale_to(1)


class EcsScaler:
    """Run the workers on AWS ECS Fargate, by changing the service's desired count."""

    def __init__(self, region: str, cluster: str, service: str):
        self._ecs = boto3.client("ecs", region_name=region)
        self._cluster = cluster
        self._service = service

    def _get_service(self) -> dict:
        response = self._ecs.describe_services(cluster=self._cluster, services=[self._service])
        if not response["services"]:
            raise RuntimeError(f"ECS service not found: {self._cluster}/{self._service}")
        return response["services"][0]

    def check_capacity(self, max_workers: int) -> None:
        """Refuse to start if the workers cannot have all the vCPUs they need."""
        needed = max_workers * self.describe()["cpus_per_worker"]
        if needed > FARGATE_VCPU_QUOTA:
            raise RuntimeError(f"{max_workers} workers need {needed:g} vCPUs, "
                               f"but the Fargate quota is {FARGATE_VCPU_QUOTA}")
        # Another service in the cluster (the API) would use a part of the quota
        names = self._ecs.list_services(cluster=self._cluster)["serviceArns"]
        services = self._ecs.describe_services(cluster=self._cluster, services=names)["services"]
        for service in services:
            is_on = service["desiredCount"] or service["runningCount"]
            if is_on and service["serviceName"] != self._service:
                raise RuntimeError(f"The service '{service['serviceName']}' is on. Set it to 0 first.")

    def scale_to(self, count: int) -> None:
        self._ecs.update_service(cluster=self._cluster, service=self._service, desiredCount=count)
        # Wait until AWS has really started (or stopped) the containers
        self._ecs.get_waiter("services_stable").wait(cluster=self._cluster, services=[self._service])
        running = self._get_service()["runningCount"]
        if running != count:
            raise RuntimeError(f"Expected {count} workers, but {running} are running")
        time.sleep(SETTLE_SECONDS)

    def describe(self) -> dict:
        """Return facts about the Fargate tasks, to save next to the results."""
        task_name = self._get_service()["taskDefinition"]
        task = self._ecs.describe_task_definition(taskDefinition=task_name)["taskDefinition"]
        return {
            "target": "AWS ECS Fargate",
            "cpus_per_worker": int(task["cpu"]) / 1024,   # AWS counts 1 vCPU as 1024
            "memory_mb_per_worker": int(task["memory"]),
        }

    def finish(self) -> None:
        """Stop all the workers, because Fargate costs money every second they run."""
        self.scale_to(0)
