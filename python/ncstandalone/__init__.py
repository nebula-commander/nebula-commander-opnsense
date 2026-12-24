"""
Standalone Nebula networks: run a plain Nebula config (one the admin brings, not one a Nebula
Commander server issues) next to ncclient's enrolled networks.

Kept free of OPNsense specifics so it can move into ncclient later (as a "local network" type
the supervisor runs): paths, the Nebula binaries and the routing layer are all passed in.

  store   validate, normalize and save configs (<base>/<id>/config.yaml + meta.json)
  certs   read a Nebula certificate with nebula-cert
  runner  supervise one Nebula per enabled config and publish its routing state
"""
