function fn() {
  // System properties win, then env vars, then localhost defaults.
  var originationUrl = karate.properties['origination.url'] || java.lang.System.getenv('ORIGINATION_URL') || 'http://localhost:8000';
  var paymentsUrl = karate.properties['payments.url'] || java.lang.System.getenv('PAYMENTS_URL') || 'http://localhost:8081';
  karate.configure('connectTimeout', 5000);
  karate.configure('readTimeout', 10000);
  return { originationUrl: originationUrl, paymentsUrl: paymentsUrl };
}
