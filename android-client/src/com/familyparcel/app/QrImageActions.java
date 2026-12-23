package com.familyparcel.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentValues;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Base64;
import android.webkit.CookieManager;
import android.webkit.WebView;
import android.widget.Toast;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONObject;

/** User-triggered image actions restricted to the paired application's own images. */
final class QrImageActions {
    private final Activity activity;private final WebView browser;private final URI trusted;
    private final ExecutorService executor=Executors.newSingleThreadExecutor();private final Handler handler=new Handler(Looper.getMainLooper());
    private volatile boolean closed;
    QrImageActions(Activity activity,WebView browser,URI trusted){this.activity=activity;this.browser=browser;this.trusted=trusted;}
    boolean longClick(){
        WebView.HitTestResult hit=browser.getHitTestResult();if(hit==null||(hit.getType()!=WebView.HitTestResult.IMAGE_TYPE&&hit.getType()!=WebView.HitTestResult.SRC_IMAGE_ANCHOR_TYPE))return false;
        String source=hit.getExtra();if(!allowed(source))return false;
        String[] choices=Build.VERSION.SDK_INT>=29?new String[]{"保存二维码到相册","分享二维码"}:new String[]{"分享二维码"};
        new AlertDialog.Builder(activity).setTitle("登录二维码").setItems(choices,(dialog,index)->load(source,Build.VERSION.SDK_INT>=29&&index==0)).setNegativeButton("取消",null).show();return true;
    }
    boolean allowed(String source){
        if(source==null||source.length()>3*1024*1024||trusted==null)return false;
        if(source.startsWith("data:image/png;base64,")||source.startsWith("data:image/jpeg;base64,"))return true;
        try{URI uri=new URI(source.startsWith("blob:")?source.substring(5):source);return ManagementActivity.sameOrigin(trusted,uri);}catch(Exception ignored){return false;}
    }
    private void load(String source,boolean save){
        if(source.startsWith("data:")){decodeData(source,save);return;}
        if(source.startsWith("blob:")){
            String literal=JSONObject.quote(source);
            String script="(()=>{const u="+literal+";const i=[...document.images].find(x=>x.currentSrc===u||x.src===u);if(!i||!i.complete||!i.naturalWidth||i.naturalWidth>1920||i.naturalHeight>1920||i.naturalWidth*i.naturalHeight>3000000)return '';try{const c=document.createElement('canvas');c.width=i.naturalWidth;c.height=i.naturalHeight;c.getContext('2d').drawImage(i,0,0);return c.toDataURL('image/png')}catch(e){return ''}})()";
            browser.evaluateJavascript(script,value->{try{String decoded=new JSONArray("["+value+"]").getString(0);decodeData(decoded,save);}catch(Exception error){fail();}});return;
        }
        String cookie=CookieManager.getInstance().getCookie(source);
        executor.execute(()->{
            HttpURLConnection connection=null;
            try{URI uri=new URI(source);if(!ManagementActivity.sameOrigin(trusted,uri))throw new Exception("invalid");connection=(HttpURLConnection)uri.toURL().openConnection();connection.setConnectTimeout(3000);connection.setReadTimeout(8000);connection.setInstanceFollowRedirects(false);if(cookie!=null)connection.setRequestProperty("Cookie",cookie);
                if(connection.getResponseCode()!=200||connection.getContentLengthLong()>2*1024*1024)throw new Exception("invalid");byte[] bytes;
                try(InputStream input=connection.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){byte[] chunk=new byte[8192];int count;while((count=input.read(chunk))>=0){if(out.size()+count>2*1024*1024)throw new Exception("invalid");out.write(chunk,0,count);}bytes=out.toByteArray();}
                process(bytes,save);
            }catch(Exception error){fail();}finally{if(connection!=null)connection.disconnect();}
        });
    }
    private void decodeData(String data,boolean save){
        if(!data.startsWith("data:image/png;base64,")&&!data.startsWith("data:image/jpeg;base64,")){fail();return;}
        executor.execute(()->{try{if(data.length()>3*1024*1024)throw new Exception("invalid");process(Base64.decode(data.substring(data.indexOf(',')+1),Base64.DEFAULT),save);}catch(Exception error){fail();}});
    }
    private void process(byte[] bytes,boolean save)throws Exception{
        if(closed||bytes.length>2*1024*1024)throw new Exception("invalid");BitmapFactory.Options bounds=new BitmapFactory.Options();bounds.inJustDecodeBounds=true;BitmapFactory.decodeByteArray(bytes,0,bytes.length,bounds);
        if(bounds.outWidth<1||bounds.outHeight<1||bounds.outWidth>1920||bounds.outHeight>1920||(long)bounds.outWidth*bounds.outHeight>3000000)throw new Exception("invalid");
        Bitmap image=BitmapFactory.decodeByteArray(bytes,0,bytes.length);if(image==null)throw new Exception("invalid");ByteArrayOutputStream output=new ByteArrayOutputStream();image.compress(Bitmap.CompressFormat.PNG,100,output);image.recycle();byte[] png=output.toByteArray();
        if(save&&Build.VERSION.SDK_INT>=29){
            ContentValues values=new ContentValues();values.put(MediaStore.Images.Media.DISPLAY_NAME,"全家取件登录二维码-"+System.currentTimeMillis()+".png");values.put(MediaStore.Images.Media.MIME_TYPE,"image/png");values.put(MediaStore.Images.Media.RELATIVE_PATH,"Pictures/全家取件");values.put(MediaStore.Images.Media.IS_PENDING,1);
            Uri uri=activity.getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,values);if(uri==null)throw new Exception("invalid");
            try{try(OutputStream file=activity.getContentResolver().openOutputStream(uri)){if(file==null)throw new Exception("invalid");file.write(png);}ContentValues done=new ContentValues();done.put(MediaStore.Images.Media.IS_PENDING,0);activity.getContentResolver().update(uri,done,null,null);}
            catch(Exception error){activity.getContentResolver().delete(uri,null,null);throw error;}
            handler.post(()->{if(!closed)Toast.makeText(activity,"已保存到相册，请到官方 App 从相册识码",Toast.LENGTH_LONG).show();});
        }else{
            String name="login-qr-"+java.util.UUID.randomUUID().toString().replace("-","")+".png";
            File path=new File(activity.getCacheDir(),name);try(FileOutputStream file=new FileOutputStream(path)){file.write(png);}
            File[] old=activity.getCacheDir().listFiles();if(old!=null)for(File entry:old)if(entry.getName().matches("login-qr-[a-f0-9]{32}\\.png")&&System.currentTimeMillis()-entry.lastModified()>900000)entry.delete();
            handler.post(()->{if(closed)return;Intent intent=new Intent(Intent.ACTION_SEND);intent.setType("image/png");intent.putExtra(Intent.EXTRA_STREAM,Uri.parse("content://com.familyparcel.app.qr/"+name));intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);activity.startActivity(Intent.createChooser(intent,"分享登录二维码"));});
        }
    }
    private void fail(){handler.post(()->{if(!closed)Toast.makeText(activity,"暂时无法保存这张图片，请使用页面中的有效二维码",Toast.LENGTH_LONG).show();});}
    void close(){closed=true;executor.shutdownNow();handler.removeCallbacksAndMessages(null);}
}
