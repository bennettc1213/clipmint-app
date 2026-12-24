// Ad-hoc sign the macOS app. Without any signature, macOS on Apple silicon reports a downloaded copy as
// "damaged and can't be opened". Ad-hoc signed, it opens after the user allows it once (Privacy & Security → Open Anyway).
// A full Apple Developer ID signature + notarization would remove that step entirely.
const { execFileSync } = require('child_process');
const path = require('path');
exports.default = async function (ctx) {
  if (ctx.electronPlatformName !== 'darwin') return;
  const app = path.join(ctx.appOutDir, `${ctx.packager.appInfo.productFilename}.app`);
  execFileSync('codesign', ['--force', '--deep', '--sign', '-', '--timestamp=none', app], { stdio: 'inherit' });
  execFileSync('codesign', ['--verify', '--deep', '--strict', '--verbose=2', app], { stdio: 'inherit' });
  console.log('ad-hoc signed', app);
};
