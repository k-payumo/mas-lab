"""MAS Python Client Library.

Provides a convenient Python interface for interacting with the MAS API.

Example:
    >>> from mas.runtime.api.client import MasClient
    >>> 
    >>> # Create client
    >>> client = MasClient("http://localhost:8080")
    >>> 
    >>> # Submit job
    >>> job = client.submit("triage checkout-service incident", scenario="baseline")
    >>> print(f"Job submitted: {job.job_id}")
    >>> 
    >>> # Wait for completion
    >>> result = client.wait(job.job_id, timeout=300)
    >>> print(f"Status: {result.status}")
    >>> 
    >>> # Get events
    >>> events = client.get_events(job.job_id)
    >>> for event in events:
    ...     print(f"{event['type']}: {event['content']}")
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional
from urllib import request
from urllib.error import HTTPError


class MasClientError(Exception):
    """Base exception for MAS client errors."""
    pass


class MasClient:
    """Python client for MAS API.
    
    Provides methods for:
    - Submitting jobs
    - Polling job status
    - Retrieving results and events
    - Cancelling jobs
    
    Example:
        >>> client = MasClient("http://localhost:8080")
        >>> job = client.submit("my prompt", scenario="baseline")
        >>> result = client.wait(job.job_id)
        >>> events = client.get_events(job.job_id)
    """
    
    def __init__(self, base_url: str = "http://localhost:8080", timeout: float = 30.0):
        """Initialize MAS client.
        
        Args:
            base_url: MAS API base URL
            timeout: HTTP request timeout in seconds
        """
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
    
    def _request(
        self,
        method: str,
        path: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Make HTTP request to MAS API.
        
        Args:
            method: HTTP method (GET, POST)
            path: API endpoint path
            data: Request body (for POST)
        
        Returns:
            Response JSON data
        
        Raises:
            MasClientError: On HTTP or communication errors
        """
        url = f"{self.base_url}{path}"
        
        try:
            if method == "GET":
                req = request.Request(url, method=method)
            else:
                body = json.dumps(data or {}).encode("utf-8")
                req = request.Request(
                    url,
                    data=body,
                    method=method,
                    headers={"Content-Type": "application/json"},
                )
            
            with request.urlopen(req, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        
        except HTTPError as e:
            try:
                error_data = json.loads(e.read().decode("utf-8"))
                raise MasClientError(f"HTTP {e.code}: {error_data.get('error', str(e))}") from e
            except Exception:
                raise MasClientError(f"HTTP {e.code}: {e.reason}") from e
        
        except Exception as e:
            raise MasClientError(f"Request failed: {str(e)}") from e
    
    def health(self) -> Dict[str, Any]:
        """Check API health.
        
        Returns:
            Health status
        """
        return self._request("GET", "/api/health")
    
    def submit(
        self,
        prompt: str,
        scenario: str = "baseline",
        config_dir: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Submit a MAS job.
        
        Args:
            prompt: User prompt/query
            scenario: MAS scenario name
            config_dir: Configuration directory path
            metadata: Additional metadata
        
        Returns:
            Job submission response with job_id
        
        Example:
            >>> job = client.submit("triage incident", scenario="baseline")
            >>> print(job["job_id"])
        """
        data: Dict[str, Any] = {
            "prompt": prompt,
            "scenario": scenario,
        }
        if config_dir:
            data["config_dir"] = config_dir
        if metadata:
            data["metadata"] = metadata
        
        return self._request("POST", "/api/jobs", data=data)
    
    def get_status(self, job_id: str) -> Dict[str, Any]:
        """Get job status.
        
        Args:
            job_id: Job ID
        
        Returns:
            Job status information
        
        Example:
            >>> status = client.get_status(job_id)
            >>> print(status["status"])  # queued, running, completed, failed
        """
        return self._request("GET", f"/api/jobs/{job_id}/status")
    
    def get_result(self, job_id: str) -> Dict[str, Any]:
        """Get complete job result.
        
        Args:
            job_id: Job ID
        
        Returns:
            Complete job result with events, metrics, traces
        
        Example:
            >>> result = client.get_result(job_id)
            >>> print(result["status"])
            >>> print(len(result["events"]))
        """
        return self._request("GET", f"/api/jobs/{job_id}/result")
    
    def get_events(self, job_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        """Get job events.
        
        Args:
            job_id: Job ID
            limit: Maximum number of events to retrieve
        
        Returns:
            List of job events
        
        Example:
            >>> events = client.get_events(job_id)
            >>> for event in events:
            ...     print(f"{event['type']}: {event['content']}")
        """
        response = self._request("GET", f"/api/jobs/{job_id}/events?limit={limit}")
        return response.get("events", [])
    
    def get_logs(self, job_id: str) -> str:
        """Get job logs.
        
        Args:
            job_id: Job ID
        
        Returns:
            Job execution logs
        
        Example:
            >>> logs = client.get_logs(job_id)
            >>> print(logs)
        """
        response = self._request("GET", f"/api/jobs/{job_id}/logs")
        return response.get("logs", "")
    
    def list_jobs(self) -> List[Dict[str, Any]]:
        """List all jobs.
        
        Returns:
            List of jobs with metadata
        
        Example:
            >>> jobs = client.list_jobs()
            >>> for job in jobs:
            ...     print(f"{job['job_id']}: {job['status']}")
        """
        response = self._request("GET", "/api/jobs")
        return response.get("jobs", [])
    
    def cancel(self, job_id: str) -> Dict[str, Any]:
        """Cancel a job.
        
        Args:
            job_id: Job ID
        
        Returns:
            Cancellation confirmation
        
        Example:
            >>> result = client.cancel(job_id)
            >>> print(result["status"])  # cancelled
        """
        return self._request("POST", f"/api/jobs/{job_id}/cancel")
    
    def wait(
        self,
        job_id: str,
        timeout: float = 300.0,
        poll_interval: float = 2.0,
    ) -> Dict[str, Any]:
        """Wait for job completion with polling.
        
        Args:
            job_id: Job ID
            timeout: Maximum time to wait in seconds
            poll_interval: Time between status checks in seconds
        
        Returns:
            Final job status
        
        Raises:
            MasClientError: On timeout or job failure
        
        Example:
            >>> job = client.submit("my prompt")
            >>> result = client.wait(job["job_id"], timeout=300)
            >>> print(result["status"])  # completed or failed
        """
        start_time = time.time()
        
        while True:
            # Check timeout
            elapsed = time.time() - start_time
            if elapsed > timeout:
                raise MasClientError(f"Job {job_id} timed out after {timeout}s")
            
            # Get status
            status = self.get_status(job_id)
            job_status = status.get("status")
            
            # Check if job is done
            if job_status == "completed":
                return status
            
            if job_status == "failed":
                error = status.get("error", "Unknown error")
                raise MasClientError(f"Job {job_id} failed: {error}")
            
            if job_status == "cancelled":
                raise MasClientError(f"Job {job_id} was cancelled")
            
            # Wait before next poll
            time.sleep(poll_interval)
    
    def submit_and_wait(
        self,
        prompt: str,
        scenario: str = "baseline",
        timeout: float = 300.0,
        poll_interval: float = 2.0,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Submit job and wait for completion.
        
        Convenience method that combines submit() and wait().
        
        Args:
            prompt: User prompt/query
            scenario: MAS scenario name
            timeout: Maximum time to wait in seconds
            poll_interval: Time between status checks in seconds
            **kwargs: Additional arguments for submit()
        
        Returns:
            Final job status
        
        Example:
            >>> result = client.submit_and_wait("triage incident", timeout=300)
            >>> events = client.get_events(result["job_id"])
        """
        job = self.submit(prompt, scenario=scenario, **kwargs)
        return self.wait(job["job_id"], timeout=timeout, poll_interval=poll_interval)
