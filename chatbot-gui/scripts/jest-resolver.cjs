const path = require('path');

module.exports = (request, options) => {
  // CRA's Jest 27 cannot resolve these React Router 7 package exports.
  if (request === 'react-router-dom' || request === 'react-router/dom') {
    const packageName = request === 'react-router/dom' ? 'react-router' : request;
    const subpath = request === 'react-router/dom' ? './dom' : '.';
    const manifestPath = require.resolve(`${packageName}/package.json`, {
      paths: [options.basedir],
    });
    const manifest = require(manifestPath);
    return path.resolve(path.dirname(manifestPath), manifest.exports[subpath].node.default);
  }
  // CRA maps CSS modules to its own dependency, which pnpm keeps isolated.
  if (request === 'identity-obj-proxy') {
    return require.resolve(request, {
      paths: [path.dirname(require.resolve('react-scripts/package.json'))],
    });
  }
  return options.defaultResolver(request, options);
};
