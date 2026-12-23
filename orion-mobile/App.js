import React, { useState, useRef, useEffect, useCallback, useMemo } from 'react';
import {
  View,
  Text,
  TextInput,
  StyleSheet,
  StatusBar,
  Platform,
  TouchableOpacity,
  ActivityIndicator,
  Linking,
  LogBox,
  BackHandler,
  SafeAreaView,
} from 'react-native';
import { WebView } from 'react-native-webview';
import * as Location from 'expo-location';
import AsyncStorage from '@react-native-async-storage/async-storage';

// Suppress non-critical development warnings
LogBox.ignoreLogs([
  'Cannot connect to Expo CLI',
  'Failed to download the latest version of React Native DevTools',
]);

const DEFAULT_SERVER_URL = 'https://orion-6iiz.onrender.com/mobile_app.html';
const STORAGE_KEY = 'ORION_MOBILE_SERVER_URL';
const TRUSTED_ORIGIN_WHITELIST = [
  'https://orion-6iiz.onrender.com',
  'http://localhost:*',
  'http://127.0.0.1:*',
];
const ALLOWED_EXTERNAL_SCHEMES = ['tel:', 'mailto:', 'sms:', 'whatsapp:'];
const TRUSTED_URL_PATTERN =
  /^(https:\/\/orion-6iiz\.onrender\.com|http:\/\/(localhost|127\.0\.0\.1)(:\d+)?)(\/|\?|#|$)/i;
const LOCATION_REQUEST_TYPES = new Set([
  'REQUEST_NATIVE_LOCATION',
  'REQUEST_LOCATION',
]);

export default function App() {
  const webViewRef = useRef(null);
  const [serverUrl, setServerUrl] = useState(DEFAULT_SERVER_URL);
  const [inputUrl, setInputUrl] = useState(DEFAULT_SERVER_URL);
  const [isUrlLoaded, setIsUrlLoaded] = useState(false);
  const [showConfig, setShowConfig] = useState(false);
  const [hasError, setHasError] = useState(false);
  const [errorDetails, setErrorDetails] = useState('');
  const [key, setKey] = useState(0);

  const lastCoordsRef = useRef(null);
  const canGoBackRef = useRef(false);

  // Memoize cache-busted URI per serverUrl/retry key so unrelated state changes do not reload WebView.
  const webViewUri = useMemo(() => {
    const sep = serverUrl.includes('?') ? '&' : '?';
    return `${serverUrl}${sep}t=${Date.now()}`;
  }, [serverUrl, key]);

  const injectLocation = useCallback((latitude, longitude, accuracy, source) => {
    const lat = Number(latitude);
    const lon = Number(longitude);
    const acc = Number.isFinite(Number(accuracy)) ? Number(accuracy) : 25;
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
    const safeSource = JSON.stringify(String(source || 'Native GPS'));
    webViewRef.current?.injectJavaScript(`
      if (typeof window.onNativeLocationUpdate === 'function') {
        window.onNativeLocationUpdate(${lat}, ${lon}, ${acc}, ${safeSource});
      }
      true;
    `);
  }, []);

  // Load saved server URL on startup
  useEffect(() => {
    (async () => {
      try {
        const saved = await AsyncStorage.getItem(STORAGE_KEY);
        if (saved && saved.trim().length > 0) {
          setServerUrl(saved.trim());
          setInputUrl(saved.trim());
        }
      } catch (err) {
        console.warn('[ORION Native] Error loading saved server URL:', err);
      } finally {
        setIsUrlLoaded(true);
      }
    })();
  }, []);

  // Save new server URL
  const handleSaveUrl = async () => {
    let cleanUrl = inputUrl.trim();
    if (!cleanUrl) return;
    if (!cleanUrl.startsWith('http://') && !cleanUrl.startsWith('https://')) {
      cleanUrl = 'https://' + cleanUrl;
    }
    if (!cleanUrl.includes('/mobile_app.html') && !cleanUrl.endsWith('.html')) {
      cleanUrl = cleanUrl.replace(/\/+$/, '') + '/mobile_app.html';
    }
    try {
      await AsyncStorage.setItem(STORAGE_KEY, cleanUrl);
      setServerUrl(cleanUrl);
      setInputUrl(cleanUrl);
      setShowConfig(false);
      setHasError(false);
      setErrorDetails('');
      setKey((prev) => prev + 1);
    } catch (err) {
      console.warn('[ORION Native] Failed to save URL:', err);
    }
  };

  const handleResetDefault = async () => {
    try {
      await AsyncStorage.removeItem(STORAGE_KEY);
      setServerUrl(DEFAULT_SERVER_URL);
      setInputUrl(DEFAULT_SERVER_URL);
      setShowConfig(false);
      setHasError(false);
      setErrorDetails('');
      setKey((prev) => prev + 1);
    } catch (err) {
      console.warn('[ORION Native] Failed to reset URL:', err);
    }
  };

  // Native Device GPS via expo-location
  const fetchAndInjectLocation = useCallback(async () => {
    try {
      const { status } = await Location.requestForegroundPermissionsAsync();
      if (status !== 'granted') {
        console.warn('[ORION Native] Location permission not granted by user');
        webViewRef.current?.injectJavaScript(`
          if (typeof window.onNativeLocationPermissionDenied === 'function') {
            window.onNativeLocationPermissionDenied();
          }
          true;
        `);
        return false;
      }

      // Step 1: Send last known position immediately
      try {
        const lastKnown = await Location.getLastKnownPositionAsync();
        if (lastKnown?.coords) {
          const { latitude, longitude, accuracy } = lastKnown.coords;
          lastCoordsRef.current = { latitude, longitude, accuracy: accuracy || 25 };
          injectLocation(latitude, longitude, accuracy || 25, 'Native GPS (Last Known)');
        }
      } catch (eQuick) {
        console.warn('[ORION Native] Last known location unavailable:', eQuick?.message || eQuick);
      }

      // Step 2: Fresh active GPS fix
      try {
        const location = await Location.getCurrentPositionAsync({
          accuracy: Location.Accuracy.Balanced,
        });

        const { latitude, longitude, accuracy } = location.coords;
        lastCoordsRef.current = { latitude, longitude, accuracy: accuracy || 10 };
        if (__DEV__) {
          console.log(`[ORION Native] GPS fixed: ${latitude}, ${longitude} (±${accuracy}m)`);
        }
        injectLocation(latitude, longitude, accuracy || 10, 'Native GPS');
      } catch (errActive) {
        if (lastCoordsRef.current) {
          if (__DEV__) {
            console.log(
              '[ORION Native] Retaining valid location fix:',
              lastCoordsRef.current.latitude,
              lastCoordsRef.current.longitude
            );
          }
        } else {
          const safeErr = JSON.stringify(String(errActive?.message || 'GPS unavailable'));
          webViewRef.current?.injectJavaScript(`
            if (typeof window.onNativeLocationError === 'function') {
              window.onNativeLocationError(${safeErr});
            }
            true;
          `);
        }
      }
      return true;
    } catch (err) {
      console.warn('[ORION Native] Permission or general location error:', err);
      return false;
    }
  }, [injectLocation]);

  // Single sequential permission request + watcher setup to avoid duplicate prompts on Android.
  useEffect(() => {
    let cancelled = false;
    let locationSubscription = null;

    (async () => {
      const granted = await fetchAndInjectLocation();
      if (!granted || cancelled) return;
      try {
        const sub = await Location.watchPositionAsync(
          {
            accuracy: Location.Accuracy.Balanced,
            timeInterval: 5000,
            distanceInterval: 10,
          },
          (newLoc) => {
            if (newLoc?.coords) {
              const { latitude, longitude, accuracy } = newLoc.coords;
              lastCoordsRef.current = { latitude, longitude, accuracy: accuracy || 10 };
              injectLocation(latitude, longitude, accuracy || 10, 'Native GPS Watcher');
            }
          }
        );
        if (cancelled) {
          sub.remove();
        } else {
          locationSubscription = sub;
        }
      } catch (err) {
        console.warn('[ORION Native] GPS watcher error:', err?.message || err);
      }
    })();

    return () => {
      cancelled = true;
      if (locationSubscription) {
        locationSubscription.remove();
      }
    };
  }, [fetchAndInjectLocation, injectLocation]);

  // Accept both REQUEST_NATIVE_LOCATION and legacy REQUEST_LOCATION from mobile_app.html.
  const handleMessage = useCallback(
    (event) => {
      try {
        const data = JSON.parse(event.nativeEvent.data);
        if (data && LOCATION_REQUEST_TYPES.has(data.type)) {
          if (lastCoordsRef.current) {
            const { latitude, longitude, accuracy } = lastCoordsRef.current;
            injectLocation(latitude, longitude, accuracy, 'Native Cache');
          }
          fetchAndInjectLocation();
        }
      } catch (e) {
        // Ignore non-JSON messages from WebView scripts.
      }
    },
    [fetchAndInjectLocation, injectLocation]
  );

  // Android hardware back button navigates WebView history before exiting the app.
  useEffect(() => {
    const onBackPress = () => {
      if (showConfig) {
        setShowConfig(false);
        return true;
      }
      if (!hasError && canGoBackRef.current && webViewRef.current) {
        webViewRef.current.goBack();
        return true;
      }
      return false;
    };
    const sub = BackHandler.addEventListener('hardwareBackPress', onBackPress);
    return () => sub.remove();
  }, [hasError, showConfig]);

  // Allow only trusted hosts + tel:/mailto:/sms:/whatsapp: external schemes; block everything else.
  const handleShouldStartLoad = useCallback((request) => {
    const url = String(request?.url || '');
    if (!url || url === 'about:blank') return true;
    if (ALLOWED_EXTERNAL_SCHEMES.some((scheme) => url.toLowerCase().startsWith(scheme))) {
      Linking.openURL(url).catch((err) => {
        console.warn('[ORION Native] Unable to open external link:', err?.message || err);
      });
      return false;
    }
    if (TRUSTED_URL_PATTERN.test(url)) {
      return true;
    }
    console.warn('[ORION Native] Blocked untrusted navigation:', url.split('?')[0]);
    return false;
  }, []);

  const handleRetry = () => {
    setHasError(false);
    setErrorDetails('');
    setKey((prev) => prev + 1);
  };

  const handleEmergencyCall = useCallback((telUrl) => {
    Linking.openURL(telUrl).catch((err) => {
      console.warn('[ORION Native] Unable to dial emergency number:', err?.message || err);
    });
  }, []);

  const renderEmergencyButtons = () => (
    <View style={styles.emergencyRow}>
      <TouchableOpacity
        style={styles.emergencyBtnPrimary}
        onPress={() => handleEmergencyCall('tel:112')}
        accessibilityRole="button"
        accessibilityLabel="Call 112 Emergency"
      >
        <Text style={styles.emergencyBtnPrimaryText}>Call 112 (Emergency)</Text>
      </TouchableOpacity>
      <TouchableOpacity
        style={styles.emergencyBtnSecondary}
        onPress={() => handleEmergencyCall('tel:1070')}
        accessibilityRole="button"
        accessibilityLabel="Call 1070 Helpline"
      >
        <Text style={styles.emergencyBtnSecondaryText}>Call 1070 (Helpline)</Text>
      </TouchableOpacity>
    </View>
  );

  if (!isUrlLoaded) {
    return (
      <View style={styles.loadingContainer}>
        <ActivityIndicator size="large" color="#00e5ff" />
        <Text style={styles.loadingText}>Initializing ORION Mobile...</Text>
      </View>
    );
  }

  return (
    <SafeAreaView style={styles.container}>
      <StatusBar barStyle="light-content" backgroundColor="#0b0f19" />

      {hasError || showConfig ? (
        <View style={styles.errorContainer}>
          <View style={styles.statusBeacon}>
            <View style={styles.statusBeaconInner} />
          </View>
          <Text style={styles.errorTitle}>
            {showConfig ? 'ORION Server Configuration' : 'Connection Standby'}
          </Text>
          <Text style={styles.errorSub}>Target Server Endpoint:</Text>

          <TextInput
            style={styles.urlInput}
            value={inputUrl}
            onChangeText={setInputUrl}
            placeholder="https://orion-6iiz.onrender.com/mobile_app.html"
            placeholderTextColor="#64748b"
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
          />

          {errorDetails && !showConfig ? (
            <Text style={styles.errorTech}>{errorDetails}</Text>
          ) : null}

          <View style={styles.btnRow}>
            <TouchableOpacity style={styles.saveBtn} onPress={handleSaveUrl}>
              <Text style={styles.saveBtnText}>Connect to Server</Text>
            </TouchableOpacity>

            <TouchableOpacity style={styles.resetBtn} onPress={handleResetDefault}>
              <Text style={styles.resetBtnText}>Reset to ORION Cloud</Text>
            </TouchableOpacity>
          </View>

          {hasError && !showConfig ? (
            <TouchableOpacity style={styles.retryBtn} onPress={handleRetry}>
              <Text style={styles.retryText}>Retry Connection</Text>
            </TouchableOpacity>
          ) : null}

          {renderEmergencyButtons()}
        </View>
      ) : (
        <WebView
          key={key}
          ref={webViewRef}
          source={{ uri: webViewUri }}
          style={{ flex: 1, backgroundColor: '#0b0f19' }}
          javaScriptEnabled={true}
          domStorageEnabled={true}
          geolocationEnabled={true}
          originWhitelist={TRUSTED_ORIGIN_WHITELIST}
          cacheEnabled={true}
          cacheMode="LOAD_DEFAULT"
          pullToRefreshEnabled={true}
          allowsBackForwardNavigationGestures={true}
          startInLoadingState={true}
          onShouldStartLoadWithRequest={handleShouldStartLoad}
          injectedJavaScriptBeforeContentLoaded={`
            window.isNativeApp = true;
            true;
          `}
          injectedJavaScript={`
            (function() {
              const toast = document.getElementById('appToast');
              if (toast) {
                toast.style.display = 'none';
                toast.classList.remove('active-toast');
                toast.textContent = '';
              }
            })();
            true;
          `}
          onMessage={handleMessage}
          onNavigationStateChange={(navState) => {
            canGoBackRef.current = Boolean(navState?.canGoBack);
          }}
          onLoadEnd={() => {
            if (lastCoordsRef.current) {
              const { latitude, longitude, accuracy } = lastCoordsRef.current;
              injectLocation(latitude, longitude, accuracy, 'Native Cache');
            }
            fetchAndInjectLocation();
          }}
          renderLoading={() => (
            <View style={styles.loadingContainer}>
              <ActivityIndicator size="large" color="#00e5ff" />
              <Text style={styles.loadingText}>
                Connecting to ORION — server may be starting (up to 15s)
              </Text>
              {renderEmergencyButtons()}
            </View>
          )}
          onError={(syntheticEvent) => {
            const { nativeEvent } = syntheticEvent;
            setHasError(true);
            setErrorDetails(nativeEvent.description || 'Connection unreachable');
          }}
          onHttpError={(syntheticEvent) => {
            const { nativeEvent } = syntheticEvent;
            const errUrl = String(nativeEvent?.url || '').split('?')[0];
            const baseUrl = String(serverUrl || '').split('?')[0];
            if (nativeEvent.statusCode >= 400 && (!errUrl || errUrl === baseUrl)) {
              setHasError(true);
              setErrorDetails(`HTTP ${nativeEvent.statusCode}`);
            }
          }}
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#0b0f19',
    paddingTop: Platform.OS === 'android' ? StatusBar.currentHeight : 44,
  },
  loadingContainer: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: '#0b0f19',
    justifyContent: 'center',
    alignItems: 'center',
    zIndex: 10,
  },
  loadingText: {
    color: '#94a3b8',
    marginTop: 14,
    fontSize: 13,
    fontWeight: '600',
  },
  errorContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    padding: 24,
    backgroundColor: '#0b0f19',
  },
  statusBeacon: {
    width: 48,
    height: 48,
    borderRadius: 24,
    borderWidth: 1,
    borderColor: 'rgba(0, 229, 255, 0.35)',
    backgroundColor: 'rgba(0, 229, 255, 0.08)',
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 16,
  },
  statusBeaconInner: {
    width: 14,
    height: 14,
    borderRadius: 7,
    backgroundColor: '#00e5ff',
  },
  errorTitle: {
    color: '#f8fafc',
    fontSize: 18,
    fontWeight: '800',
    marginBottom: 8,
    textAlign: 'center',
  },
  errorSub: {
    color: '#94a3b8',
    fontSize: 13,
    textAlign: 'center',
    marginBottom: 12,
  },
  urlInput: {
    width: '100%',
    backgroundColor: '#1e293b',
    borderWidth: 1,
    borderColor: '#334155',
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 12,
    color: '#00e5ff',
    fontFamily: Platform.OS === 'android' ? 'monospace' : 'Courier',
    fontSize: 12,
    marginBottom: 14,
  },
  errorTech: {
    color: '#ef4444',
    fontSize: 12,
    marginBottom: 16,
    textAlign: 'center',
  },
  btnRow: {
    width: '100%',
    gap: 10,
    marginBottom: 12,
  },
  saveBtn: {
    backgroundColor: '#00e5ff',
    paddingVertical: 14,
    borderRadius: 10,
    alignItems: 'center',
  },
  saveBtnText: {
    color: '#090d16',
    fontWeight: '800',
    fontSize: 14,
    letterSpacing: 0.5,
  },
  resetBtn: {
    backgroundColor: 'rgba(255, 255, 255, 0.06)',
    borderWidth: 1,
    borderColor: 'rgba(255, 255, 255, 0.12)',
    paddingVertical: 12,
    borderRadius: 10,
    alignItems: 'center',
  },
  resetBtnText: {
    color: '#94a3b8',
    fontWeight: '600',
    fontSize: 13,
  },
  retryBtn: {
    paddingVertical: 10,
    alignItems: 'center',
  },
  retryText: {
    color: '#38bdf8',
    fontSize: 13,
    fontWeight: '600',
  },
  emergencyRow: {
    width: '100%',
    gap: 10,
    marginTop: 22,
    paddingHorizontal: 24,
  },
  emergencyBtnPrimary: {
    backgroundColor: '#ef4444',
    paddingVertical: 15,
    borderRadius: 10,
    alignItems: 'center',
  },
  emergencyBtnPrimaryText: {
    color: '#ffffff',
    fontWeight: '800',
    fontSize: 14,
    letterSpacing: 0.4,
  },
  emergencyBtnSecondary: {
    backgroundColor: '#1e293b',
    borderWidth: 1,
    borderColor: '#f59e0b',
    paddingVertical: 14,
    borderRadius: 10,
    alignItems: 'center',
  },
  emergencyBtnSecondaryText: {
    color: '#f8fafc',
    fontWeight: '700',
    fontSize: 14,
  },
});
