const path = window.location.pathname;
const operations = /^\/(?:console|report)\/?$/.test(path)
  || /^\/(?:responder|location-share)\/[a-f0-9]{64}\/?$/.test(path);

// Each surface loads only its own styles and entry point.
if (operations) {
  void import('./main');
} else {
  void import('./site/main');
}
