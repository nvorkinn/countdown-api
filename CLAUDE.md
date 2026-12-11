# Notes for coding agents

## Adding a route

countdown-server serves every route in `paths`, and its contract test fails until it does. Merging a new route here
opens or updates countdown-server's bump PR (`chore/bump-countdown-api`), and the route is implemented on that PR, not
a separate one. Name the new routes countdown-server needs in this PR's description, so the work on the bump PR is clear.
