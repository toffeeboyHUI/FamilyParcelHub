package com.familyparcel.app;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Build;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;

/** Explicit user installation after package, size, digest, and stable release certificate checks. */
final class AppUpdater {
    static final int MAX_APK=30*1024*1024;
    static final class Release {
        final int versionCode;final String versionName,sha256,url,filename,notes;final long size;final boolean remote;
        Release(JSONObject json,boolean remote)throws Exception{
            if(json.optInt("schema_version",0)!=1||!"com.familyparcel.app".equals(json.optString("package_id")))throw new Exception("invalid");
            versionCode=json.optInt("version_code",0);versionName=json.optString("version_name","");sha256=json.optString("sha256","").toLowerCase(Locale.ROOT);
            size=json.optLong("size",-1);url=json.optString("download_url","");filename=json.optString("download_filename","");notes=json.optString("notes","");this.remote=remote;
            if(versionCode<1||versionName.isEmpty()||versionName.length()>64||!sha256.matches("[0-9a-f]{64}")||size<1||size>MAX_APK||!filename.matches("[A-Za-z0-9_.-]{1,150}\\.apk")||notes.length()>4000)throw new Exception("invalid");
        }
    }
    private final FnShareTransport shares=new FnShareTransport();
    Release check(FeedTransport.Config config)throws Exception{
        String error="network";
        if(!config.localUrl.isEmpty())try{return new Release(new JSONObject(new String(local(config,"/api/mobile-release",128*1024),StandardCharsets.UTF_8)),false);}catch(Exception localFailure){error=FeedTransport.errorCode(localFailure);}
        if("fn_share".equals(config.remoteKind)&&!config.remoteUrl.isEmpty())return new Release(new JSONObject(new String(shares.fetchBytes(config,"family-parcel-android-release.json",128*1024),StandardCharsets.UTF_8)),true);
        throw new Exception(error);
    }
    File download(Context context,FeedTransport.Config config,Release release)throws Exception{
        byte[] bytes;
        if(release.remote)bytes=shares.fetchBytes(config,release.filename,MAX_APK);
        else{
            URI source=new URI(config.localUrl),target=source.resolve(release.url);
            if(!ManagementActivity.sameOrigin(source,target)||!"/api/mobile-release/apk".equals(target.getPath())||target.getRawQuery()!=null||target.getFragment()!=null)throw new Exception("invalid");
            bytes=local(config,"/api/mobile-release/apk",MAX_APK);
        }
        if(bytes.length!=release.size||!hex(MessageDigest.getInstance("SHA-256").digest(bytes)).equals(release.sha256))throw new Exception("invalid");
        File temp=new File(context.getCacheDir(),"download-update.tmp"),verified=new File(context.getCacheDir(),"verified-update.apk");
        try(FileOutputStream stream=new FileOutputStream(temp)){stream.write(bytes);stream.getFD().sync();}
        try{
            verifyArchive(context,temp,release);
            if(verified.exists()&&!verified.delete())throw new Exception("invalid");
            if(!temp.renameTo(verified))throw new Exception("invalid");return verified;
        }finally{temp.delete();}
    }
    static void verifyArchive(Context context,File file,Release release)throws Exception{
        PackageManager manager=context.getPackageManager();int flags=Build.VERSION.SDK_INT>=28?PackageManager.GET_SIGNING_CERTIFICATES:PackageManager.GET_SIGNATURES;
        PackageInfo current=manager.getPackageInfo(context.getPackageName(),flags),archive=manager.getPackageArchiveInfo(file.getAbsolutePath(),flags);
        if(archive==null||!context.getPackageName().equals(archive.packageName)||code(archive)!=release.versionCode||code(archive)<=code(current))throw new Exception("invalid");
        Signature[] installed=Build.VERSION.SDK_INT>=28?current.signingInfo.getApkContentsSigners():current.signatures;
        Signature[] candidate=Build.VERSION.SDK_INT>=28?archive.signingInfo.getApkContentsSigners():archive.signatures;
        if(installed==null||candidate==null||installed.length==0||installed.length!=candidate.length)throw new Exception("invalid");
        Set<String> expected=new HashSet<>(),actual=new HashSet<>();for(Signature item:installed)expected.add(hex(MessageDigest.getInstance("SHA-256").digest(item.toByteArray())));for(Signature item:candidate)actual.add(hex(MessageDigest.getInstance("SHA-256").digest(item.toByteArray())));
        if(!expected.equals(actual))throw new Exception("invalid");
    }
    static long code(PackageInfo info){return Build.VERSION.SDK_INT>=28?info.getLongVersionCode():info.versionCode;}
    static String hex(byte[] bytes){StringBuilder value=new StringBuilder(bytes.length*2);for(byte item:bytes)value.append(String.format(Locale.ROOT,"%02x",item&255));return value.toString();}
    private byte[] local(FeedTransport.Config config,String path,int max)throws Exception{
        URI base=new URI(config.localUrl),target=base.resolve(path);if(!FeedLogic.isPrivateHost(base.getHost())||FeedLogic.safeEndpoint(target.toString()).isEmpty())throw new Exception("invalid");
        HttpURLConnection connection=(HttpURLConnection)target.toURL().openConnection();
        try{
            connection.setConnectTimeout(2200);connection.setReadTimeout(15000);connection.setInstanceFollowRedirects(false);connection.setRequestProperty("Authorization","Bearer "+config.localKey);connection.setRequestProperty("Cache-Control","no-cache");
            int status=connection.getResponseCode();if(status==401||status==403)throw new Exception("auth");if(status!=200)throw new Exception("network");if(connection.getContentLengthLong()>max)throw new Exception("invalid");
            try(InputStream stream=connection.getInputStream();java.io.ByteArrayOutputStream output=new java.io.ByteArrayOutputStream()){
                byte[] buffer=new byte[16384];int count;while((count=stream.read(buffer))>=0){if(output.size()+count>max)throw new Exception("invalid");output.write(buffer,0,count);}return output.toByteArray();
            }
        }finally{connection.disconnect();}
    }
}
