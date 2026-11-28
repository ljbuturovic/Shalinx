// Keep microphone input while other apps play through the iPhone speaker or
// a Bluetooth A2DP output. AudioStream otherwise selects a record-only session.
const fs = require('node:fs');
const path = require('node:path');

const source = path.join(process.cwd(), 'node_modules', 'expo-audio', 'ios', 'AudioStream.swift');
const original = 'try session.setCategory(.record, mode: .measurement)';
const previous = 'try session.setCategory(.playAndRecord, mode: .measurement, options: [.mixWithOthers, .defaultToSpeaker])';
const replacement = 'try session.setCategory(.playAndRecord, mode: .measurement, options: [.mixWithOthers, .defaultToSpeaker, .allowBluetoothA2DP])';
const contents = fs.readFileSync(source, 'utf8');
if (contents.includes(replacement)) process.exit(0);
const match = contents.includes(previous) ? previous : original;
if (!contents.includes(match)) throw new Error(`Unexpected expo-audio AudioStream.swift: ${source}`);
fs.writeFileSync(source, contents.replace(match, replacement));
console.log('Patched expo-audio iOS microphone stream to preserve speaker and Bluetooth A2DP playback.');
