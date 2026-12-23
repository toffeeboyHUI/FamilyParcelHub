package com.familyparcel.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import org.json.JSONObject;

/** Low-frequency network-constrained update checks; Android may defer them for battery policy. */
public final class UpdateJobService extends JobService {
    private volatile boolean cancelled;
    static final int JOB_ID=4130;
    static void schedule(Context context){
        JobScheduler scheduler=(JobScheduler)context.getSystemService(Context.JOB_SCHEDULER_SERVICE);
        if(scheduler.getPendingJob(JOB_ID)!=null)return;
        scheduler.schedule(new JobInfo.Builder(JOB_ID,new ComponentName(context,UpdateJobService.class))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setRequiresBatteryNotLow(true)
            .setPeriodic(12*60*60*1000L,2*60*60*1000L).setPersisted(true).build());
    }
    @Override public boolean onStartJob(JobParameters parameters){
        cancelled=false;
        new Thread(()->{
            try{
                FeedTransport.Config config=new FeedTransport.Config(new JSONObject(new SecureStore(this).read("connection")));
                AppUpdater.Release release=new AppUpdater().check(config);long current=AppUpdater.code(getPackageManager().getPackageInfo(getPackageName(),0));
                if(!cancelled&&release.versionCode>current)notifyRelease(release);
            }catch(Exception ignored){}
            if(!cancelled)jobFinished(parameters,false);
        },"parcel-update-check").start();
        return true;
    }
    private void notifyRelease(AppUpdater.Release release){
        if(Build.VERSION.SDK_INT>=33&&checkSelfPermission("android.permission.POST_NOTIFICATIONS")!=PackageManager.PERMISSION_GRANTED)return;
        android.content.SharedPreferences prefs=getSharedPreferences("MainActivity",MODE_PRIVATE);
        if(release.versionCode<=prefs.getLong("update_notified_version",0)||release.versionCode<=prefs.getLong("update_auto_prompted",0))return;
        NotificationManager manager=(NotificationManager)getSystemService(NOTIFICATION_SERVICE);
        NotificationChannel channel=new NotificationChannel("app-updates","全家取件版本更新",NotificationManager.IMPORTANCE_DEFAULT);channel.setDescription("有新版本时提醒，点开后可下载并确认安装");manager.createNotificationChannel(channel);
        Intent launch=new Intent(this,MainActivity.class).putExtra("check_update",true).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP|Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent click=PendingIntent.getActivity(this,JOB_ID,launch,PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
        manager.notify(JOB_ID,new Notification.Builder(this,"app-updates").setSmallIcon(R.drawable.ic_parcel).setContentTitle("全家取件 "+release.versionName+" 可更新").setContentText("点开查看更新，下载后由安卓系统确认安装").setContentIntent(click).setOnlyAlertOnce(true).setAutoCancel(true).build());
        prefs.edit().putLong("update_notified_version",release.versionCode).apply();
    }
    @Override public boolean onStopJob(JobParameters parameters){cancelled=true;return false;}
}
