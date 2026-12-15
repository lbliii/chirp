"""Opt-in, provisional production profile for tenant-aware Chirp apps.

Build a root App with ProductionProfile(...).build(), register routes and
mounts as usual, then call app.freeze() to validate the completed policy.
Use guest_routes for optional identity or stateless_routes for anonymous
GET/HEAD requests. Both still resolve tenants. Only profiles with auth
require the sessions extra.
"""

from chirp.app.production import ProductionProfile, RequestResource, Tenant

__all__ = ["ProductionProfile", "RequestResource", "Tenant"]
