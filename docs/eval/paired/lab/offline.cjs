// Promptfoo can send a one-time opt-out event even with telemetry disabled.
// This entry point runs a file-only exercise, so no outbound sockets are needed.
const net = require('node:net');
net.Socket.prototype.connect = function () {
  throw new Error('Network disabled in the offline replay');
};
