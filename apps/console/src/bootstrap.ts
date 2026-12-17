const path = window.location.pathname;
if (/^\/(?:console|report|responder|location-share)(?:\/|$)/.test(path)) {
  void import('./main');
} else {
  void import('./site/main');
}
