"""HTTP API of the studio, split into one class per area.

``mousekinetics.app`` creates the application and mounts the routers of these classes.
Every class gets the shared :class:`AppContext` (the open project and its helpers)."""
