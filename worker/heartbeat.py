"""
Keep an SQS message hidden for as long as we are working on it.

Without this, a conversion longer than the visibility timeout would make the
message reappear, and a second worker would start the same job.
"""

import logging
import threading

logger = logging.getLogger("worker")


class Heartbeat:
    """
    Renew the visibility timeout of one message from a background thread.

        with Heartbeat(sqs, queue_url, receipt_handle, timeout=300, interval=60):
            ...slow work...        # the message stays hidden during this block

    If the whole worker crashes, this thread dies with it. Nobody renews the
    message any more, so it reappears and another worker takes the job.
    """

    def __init__(self, sqs, queue_url: str, receipt_handle: str, timeout: int, interval: int):
        self._sqs = sqs
        self._queue_url = queue_url
        self._receipt_handle = receipt_handle
        self._timeout = timeout
        self._interval = interval
        self._stop = threading.Event()
        # daemon=True: this thread never keeps a finished program alive
        self._thread = threading.Thread(target=self._beat_until_stopped, daemon=True)

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exception_details) -> None:
        self._stop.set()
        self._thread.join()

    def _beat_until_stopped(self) -> None:
        # wait() returns False after each interval, and True once we are told to stop
        while not self._stop.wait(self._interval):
            try:
                self._sqs.change_message_visibility(
                    QueueUrl=self._queue_url,
                    ReceiptHandle=self._receipt_handle,
                    VisibilityTimeout=self._timeout,
                )
                logger.info("heartbeat: message hidden for another %d s", self._timeout)
            except Exception as error:
                # Don't stop the conversion for this: the next beat may work
                logger.warning("heartbeat failed: %s", error)
