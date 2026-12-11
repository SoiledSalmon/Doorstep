module.exports = ({ config }) => ({
  ...config,
  plugins: [
    'expo-secure-store',
    'expo-camera',
    ['expo-build-properties', {
      android: { usesCleartextTraffic: process.env.DOORSTEP_LOCAL_ANDROID === '1' },
    }],
  ],
});
