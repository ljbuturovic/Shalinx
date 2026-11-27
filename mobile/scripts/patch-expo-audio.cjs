// expo-audio's AudioStream currently switches iOS to a record-only session
// when start() runs. That interrupts music playing in another app, even after
// setAudioModeAsync({ interruptionMode: 'mixWithOthers' }). Keep microphone input
// while allowing playback to continue through the built-in speaker.
const fs = require('node:fs');
const path = require('node:path');

const source = path.join(process.cwd(), 'node_modules', 'expo-audio', 'ios', 'AudioStream.swift');
const original = 'try session.setCategory(.record, mode: .measurement)';
const replacement = 'try session.setCategory(.playAndRecord, mode: .measurement, options: [.mixWithOthers, .defaultToSpeaker])';
const contents = fs.readFileSync(source, 'utf8');
if (contents.includes(replacement)) process.exit(0);
if (!contents.includes(original)) throw new Error(`Unexpected expo-audio AudioStream.swift: ${source}`);
fs.writeFileSync(source, contents.replace(original, replacement));
console.log('Patched expo-audio iOS microphone stream to mix with speaker playback.');
