"""Protection layers. Each one can be applied and lifted independently and is idempotent."""

from .browsers import BrowserPolicyLayer
from .firewall import FirewallLayer
from .hosts import HostsLayer
from .internet import InternetKillSwitchLayer
from .processes import ProcessLayer

__all__ = ["BrowserPolicyLayer", "FirewallLayer", "HostsLayer", "InternetKillSwitchLayer", "ProcessLayer"]
