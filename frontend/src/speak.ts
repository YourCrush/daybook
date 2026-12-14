// Reading text aloud with the computer's own voices (Web Speech API). Works in
// the app window on Windows (Edge WebView2) and macOS (WebKit), offline.

export const canSpeak = typeof window !== "undefined" && "speechSynthesis" in window;

function pickVoice(): SpeechSynthesisVoice | undefined {
  const voices = window.speechSynthesis.getVoices();
  const lang = navigator.language || "en-US";
  const local = voices.filter((v) => v.localService);
  return (
    local.find((v) => v.lang === lang && v.default) ??
    local.find((v) => v.lang === lang) ??
    local.find((v) => v.lang.startsWith(lang.slice(0, 2))) ??
    voices.find((v) => v.default)
  );
}

export function speak(text: string): void {
  if (!canSpeak) return;
  stopSpeaking();
  const u = new SpeechSynthesisUtterance(text);
  const voice = pickVoice();
  if (voice) u.voice = voice;
  u.rate = 1;
  window.speechSynthesis.speak(u);
}

export function stopSpeaking(): void {
  if (canSpeak) window.speechSynthesis.cancel();
}
