package com.familyparcel.app;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Handler;
import android.os.Looper;
import android.util.LruCache;
import android.widget.ImageView;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.lang.ref.WeakReference;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** Small public-CDN previews only: no platform login, headers, browser or disk cache. */
final class ProductImages {
    private static final int MAX_BYTES=768*1024;
    private static final LruCache<String,Bitmap> cache=new LruCache<String,Bitmap>(2*1024*1024){protected int sizeOf(String key,Bitmap b){return b.getByteCount();}};
    private static final ThreadPoolExecutor queue=new ThreadPoolExecutor(1,1,20,TimeUnit.SECONDS,new ArrayBlockingQueue<Runnable>(12),new ThreadPoolExecutor.DiscardOldestPolicy());
    private static final Handler ui=new Handler(Looper.getMainLooper());
    static void load(ImageView view,String raw){
        String url=ProductImageUrl.safe(raw);if(url.isEmpty())return;view.setTag(url);
        Bitmap existing=cache.get(url);if(existing!=null){view.setImageBitmap(existing);return;}
        WeakReference<ImageView> target=new WeakReference<>(view);
        queue.execute(()->{
            ImageView start=target.get();if(start==null||!url.equals(start.getTag()))return;
            Bitmap found=cache.get(url);if(found==null)found=fetch(url);
            if(found==null)return;cache.put(url,found);final Bitmap image=found;
            ui.post(()->{ImageView current=target.get();if(current!=null&&url.equals(current.getTag()))current.setImageBitmap(image);});
        });
    }
    private static Bitmap fetch(String url){
        HttpsURLConnection connection=null;
        try{
            connection=(HttpsURLConnection)new URL(url).openConnection();connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(5000);connection.setReadTimeout(5000);connection.setUseCaches(false);
            connection.setRequestProperty("Accept","image/jpeg,image/png,image/webp");
            if(connection.getResponseCode()!=200||connection.getContentLength()>MAX_BYTES)return null;
            String type=connection.getContentType();if(type==null||!type.toLowerCase(java.util.Locale.ROOT).matches("image/(jpeg|png|webp)(;.*)?"))return null;
            ByteArrayOutputStream bytes=new ByteArrayOutputStream();
            try(InputStream in=connection.getInputStream()){byte[] buffer=new byte[8192];int n;while((n=in.read(buffer))!=-1){if(bytes.size()+n>MAX_BYTES)return null;bytes.write(buffer,0,n);}}
            byte[] raw=bytes.toByteArray();BitmapFactory.Options options=new BitmapFactory.Options();options.inJustDecodeBounds=true;BitmapFactory.decodeByteArray(raw,0,raw.length,options);
            if(options.outWidth<1||options.outHeight<1||(long)options.outWidth*options.outHeight>16000000)return null;
            options.inSampleSize=1;while(Math.max(options.outWidth,options.outHeight)/options.inSampleSize>256)options.inSampleSize*=2;
            options.inJustDecodeBounds=false;return BitmapFactory.decodeByteArray(raw,0,raw.length,options);
        }catch(Exception unavailable){return null;}finally{if(connection!=null)connection.disconnect();}
    }
}
