// Loaded before chiitiler by start_server.sh. chiitiler 2.1.1 listens on every
// network interface and has no option for one address. It reads any local file
// that a posted style names, so other machines must not reach it.
const { Server } = require('node:net');
const listen = Server.prototype.listen;
Server.prototype.listen = function (port, host, ...rest) {
    if (typeof port !== 'number') throw new Error('localhost_only.cjs expects listen(port, host)');
    return listen.call(this, port, '127.0.0.1', ...rest);
};
