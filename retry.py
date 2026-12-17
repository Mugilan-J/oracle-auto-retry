
import os
import oci
import subprocess

STACK_ID = os.environ["OCI_STACK_ID"]
VM_NAME = "hermes-ai-server"

config = {
    "user": os.environ["OCI_USER"],
    "tenancy": os.environ["OCI_TENANCY"],
    "fingerprint": os.environ["OCI_FINGERPRINT"],
    "region": os.environ["OCI_REGION"],
    "key_content": os.environ["OCI_PRIVATE_KEY"]
}

oci.config.validate_config(config)

rm = oci.resource_manager.ResourceManagerClient(config)
compute = oci.core.ComputeClient(config)
models = oci.resource_manager.models


def stop_retry(message):
    print(message)
    subprocess.run(
        ["gh", "workflow", "disable", "auto-retry.yml"],
        check=True
    )


def main():
    stack = rm.get_stack(STACK_ID).data

    instances = oci.pagination.list_call_get_all_results(
        compute.list_instances,
        compartment_id=stack.compartment_id,
        display_name=VM_NAME
    ).data

    for vm in instances:
        if vm.lifecycle_state != "TERMINATED":
            stop_retry(
                "Instance already exists. Retries stopped."
            )
            return

    jobs = rm.list_jobs(
        stack_id=STACK_ID,
        sort_by="TIMECREATED",
        sort_order="DESC",
        limit=10
    ).data

    for job in jobs:
        if job.lifecycle_state in (
            "ACCEPTED", "IN_PROGRESS", "CANCELING"
        ):
            print("Another job is active. Skipping.")
            return

    previous = next(
        (j for j in jobs if j.operation == "APPLY"),
        None
    )

    if previous:
        if previous.lifecycle_state == "SUCCEEDED":
            stop_retry("Previous Apply succeeded.")
            return

        if previous.lifecycle_state != "FAILED":
            stop_retry("Unexpected job state.")
            return

        logs = rm.get_job_logs(
            previous.id,
            level_greater_than_or_equal_to="ERROR"
        ).data

        log_text = str(logs).lower()

        if "out of host capacity" not in log_text:
            stop_retry(
                "Non-capacity error. Check Oracle logs."
            )
            return

    details = models.CreateJobDetails(
        stack_id=STACK_ID,
        display_name="Automatic VM retry",
        operation="APPLY",
        apply_job_plan_resolution=(
            models.ApplyJobPlanResolution(
                is_auto_approved=True
            )
        )
    )

    rm.create_job(
        details,
        retry_strategy=oci.retry.NoneRetryStrategy()
    )

    print("Apply submitted. Check next scheduled run.")


if __name__ == "__main__":
    try:
        main()

    except oci.exceptions.ServiceError as error:
        if error.status == 429:
            print("Rate limited. Cooling down for 60 minutes.")
        else:
            print(f"Oracle API error: {error.status}")

        raise SystemExit(1)
