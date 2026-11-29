# Networking notes

## TCP connection setup

A TCP connection is established with a three-way handshake. The client sends a SYN segment, the
server answers with SYN-ACK, and the client confirms with ACK.

## Connection resets

Either side can abort a connection by sending a segment with the RST flag set. Socket APIs
typically report this as `ECONNRESET` ("connection reset by peer"). A normal close uses FIN
segments instead.

## DNS record types

- `A` maps a name to an IPv4 address.
- `AAAA` maps a name to an IPv6 address.
- `CNAME` declares that a name is an alias of another name.
