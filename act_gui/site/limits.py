#
# This source file is part of the Alexandria Chemistry Toolkit.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
"""!
@file
@brief A limit on the number of requests of one address.

The database is given a few rows at a time. Somebody who asks for page
after page gets all of it in the end; the limit makes that slow, and the
refusals are counted so that it shows.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Deque, Dict


class RateLimiter:
    """!
    @brief Counts the requests of each address in the last minute.
    """

    ## The most addresses that are remembered
    MAX_ADDRESSES = 20000

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        """!
        @brief Start without requests.
        @param per_minute The number of requests of one address in a minute.
        @param clock      A function that gives the time in seconds.
        """
        self.per_minute = max(1, per_minute)
        self.clock = clock
        ## The number of requests that were refused
        self.refused = 0
        self._times: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, address: str) -> bool:
        """!
        @brief Count a request.
        @param address Who asks.
        @return Whether the request is within the limit.
        """
        now = self.clock()
        with self._lock:
            if len(self._times) > self.MAX_ADDRESSES:
                # Forget who has not asked in the last minute
                for known in [a for a, times in self._times.items()
                              if not times or now - times[-1] > 60]:
                    del self._times[known]
            times = self._times.setdefault(address, deque())
            while times and now - times[0] > 60:
                times.popleft()
            if len(times) >= self.per_minute:
                self.refused += 1
                return False
            times.append(now)
            return True
