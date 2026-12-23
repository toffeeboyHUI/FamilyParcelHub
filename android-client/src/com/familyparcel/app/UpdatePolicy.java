package com.familyparcel.app;

/** Pure lifecycle policy; the trusted manifest and APK verification remain in AppUpdater. */
final class UpdatePolicy {
    static final long AUTO_INTERVAL_MS=5*60*1000L;
    private UpdatePolicy(){}
    static boolean shouldCheck(long now,long lastAttempt,long checkedAppVersion,long currentAppVersion,boolean connected){
        if(!connected)return false;
        return checkedAppVersion!=currentAppVersion||lastAttempt<=0||now<lastAttempt||now-lastAttempt>=AUTO_INTERVAL_MS;
    }
    static boolean shouldPrompt(long candidate,long installed,long lastPrompted,boolean manual){
        return candidate>installed&&(manual||candidate>lastPrompted);
    }
}
