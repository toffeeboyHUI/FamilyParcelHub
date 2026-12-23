package com.familyparcel.app;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import java.nio.charset.StandardCharsets;

/** Device-bound storage; no platform credentials exist in this application. */
final class SecureStore {
    private static final String ALIAS = "family-parcel-connection-v1";
    private final Context context;
    SecureStore(Context context) { this.context = context.getApplicationContext(); }

    private SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore"); store.load(null);
        if (store.containsAlias(ALIAS)) return ((KeyStore.SecretKeyEntry) store.getEntry(ALIAS, null)).getSecretKey();
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true).build());
        return generator.generateKey();
    }

    void write(String name, String value) throws Exception {
        byte[] plain = value.getBytes(StandardCharsets.UTF_8);
        if (plain.length > FeedTransport.MAX_BYTES) throw new Exception("invalid");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.ENCRYPT_MODE, key());
        byte[] encrypted = cipher.doFinal(plain);
        AtomicFile file = new AtomicFile(new File(context.getFilesDir(), name + ".sealed"));
        FileOutputStream stream = null;
        try {
            stream = file.startWrite();
            stream.write(1); stream.write(cipher.getIV().length); stream.write(cipher.getIV()); stream.write(encrypted);
            file.finishWrite(stream);
        } catch (Exception error) { if (stream != null) file.failWrite(stream); throw error; }
    }

    String read(String name) throws Exception {
        AtomicFile file = new AtomicFile(new File(context.getFilesDir(), name + ".sealed"));
        byte[] bytes = file.readFully();
        if (bytes.length < 30 || bytes.length > FeedTransport.MAX_BYTES + 128 || bytes[0] != 1 || bytes[1] != 12) throw new Exception("invalid");
        byte[] iv = new byte[12]; System.arraycopy(bytes, 2, iv, 0, 12);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, iv));
        return new String(cipher.doFinal(bytes, 14, bytes.length - 14), StandardCharsets.UTF_8);
    }
}
