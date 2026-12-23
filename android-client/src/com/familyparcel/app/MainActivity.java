package com.familyparcel.app;

import android.app.Activity;
import android.app.Dialog;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.drawable.GradientDrawable;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONObject;
import java.io.InputStream;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int BG=VisualStyle.CANVAS, INK=VisualStyle.INK, MUTED=VisualStyle.MUTED, PEACH=VisualStyle.PEACH, MINT=VisualStyle.MINT;
    private static final int TEAL = VisualStyle.TEAL, LINE = Color.rgb(220,229,237), RED = VisualStyle.RED;
    private static final String BOOTSTRAP = "https://parcel.example.invalid";
    private static final long REMOTE_TRACK_MS=600000;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final ExecutorService updateExecutor = Executors.newSingleThreadExecutor();
    private final FeedTransport transport = new FeedTransport();
    private final AppUpdater updater = new AppUpdater();
    private final FnUploadTransport remoteUploader = new FnUploadTransport();
    private SecureStore storage;
    private FeedTransport.Config config = new FeedTransport.Config();
    private FeedData data;
    private final RefreshChanges refreshChanges=new RefreshChanges();
    private String dataReadIdentity="";
    private LinearLayout root, body;
    private TextView freshness;
    private Button refreshButton;
    private Button collectedButton;
    private android.widget.ProgressBar refreshSpinner;
    private boolean reveal, loading, destroyed, resumed;
    private boolean checkingUpdate,downloadingUpdate;
    private boolean includeHistorical;
    private boolean requestingQuery,remoteFromAttention;
    private String activeRefreshId="",actionNotice="";
    private boolean pendingManualQuery;
    private int pendingManualGeneration;
    private String pendingManualBinding="";
    private long activeRefreshDeadline,progressSnapshotAttempt;
    private int progressSnapshotCompleted=-1;
    private FeedData.Refresh reportedRefresh;
    private FeedData.Refresh awaitingSnapshot;
    private long snapshotDeadline;
    private int snapshotReadAttempts;
    private String remoteRequestId="";
    private long remoteDeadline,capabilityCheckedAt;
    private AppUpdater.Release availableRelease;
    private boolean pendingUpdatePrompt;
    private AlertDialog updateDialog;
    private String state = "in_transit", placeType = "all", placeId = "", phoneId = "", channel = "本机保存", lastError = "";
    private String readFailureCode="",cacheWarning="";
    private int generation;
    private Dialog openedDialog;
    private DialogSheet activeParcelSheet;
    private String activeParcelId="",activeParcelRevision="";
    private ScrollView parcelScroll;
    private String page="pickup",renderedPage="pickup",searchQuery="",familySearch="",familyFilter="all";
    private android.widget.EditText familySearchView;
    private int pickupColumns=2;
    private boolean pickupOnly;
    private String pickupSort="default";
    private int insetLeft,insetRight,insetTop,insetBottom,lastLayoutWidth,lastLayoutHeight;
    private boolean layoutScheduled,markingCollected,phoneOrderBusy;
    private int phoneOrderSequence;
    private boolean missingExpanded;
    private boolean uncertainExpanded;
    private int logisticsLimit=40;
    private final Map<String,Integer> pageScroll=new LinkedHashMap<>();
    private Typeface titleTypeface=Typeface.create("sans-serif",Typeface.NORMAL),bodyTypeface=Typeface.create("sans-serif",Typeface.NORMAL);
    private final Runnable periodicRefresh = () -> { if (resumed) {if(!remoteRequestId.isEmpty())pollRemoteRefresh();else pullSnapshot();} };
    private static final class LockerClockTag {final FeedData.Parcel parcel;final boolean detail;LockerClockTag(FeedData.Parcel p,boolean d){parcel=p;detail=d;}}
    private final Runnable lockerClockTick=new Runnable(){public void run(){if(!resumed||destroyed)return;updateLockerClocks(root);if(openedDialog!=null&&openedDialog.isShowing())updateLockerClocks(openedDialog.getWindow().getDecorView());scheduleLockerClock();}};
    private void scheduleLockerClock(){handler.removeCallbacks(lockerClockTick);if(resumed&&!destroyed)handler.postDelayed(lockerClockTick,60050-System.currentTimeMillis()%60000);}
    private void updateLockerClocks(View view){if(view==null)return;if(view instanceof TextView&&view.getTag() instanceof LockerClockTag){LockerClockTag tag=(LockerClockTag)view.getTag();((TextView)view).setText(tag.detail?tag.parcel.lockerTiming.detail(System.currentTimeMillis()):tag.parcel.lockerTiming.caption(System.currentTimeMillis()));}if(view instanceof android.view.ViewGroup){android.view.ViewGroup group=(android.view.ViewGroup)view;for(int i=0;i<group.getChildCount();i++)updateLockerClocks(group.getChildAt(i));}}
    private void addLockerClock(LinearLayout host,FeedData.Parcel parcel,boolean detail){if(parcel.lockerTiming==null||!UiLogic.currentPickup(parcel))return;if(!UiLogic.currentLockerSource(parcel))return;String caption=detail?parcel.lockerTiming.detail(System.currentTimeMillis()):parcel.lockerTiming.caption(System.currentTimeMillis());if(caption.isEmpty())return;TextView view=text(caption,detail?14:13,parcel.retained?RED:MUTED,parcel.retained);view.setTag(new LockerClockTag(parcel,detail));view.setPadding(0,dp(3),0,dp(2));host.addView(view);}


    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        storage = new SecureStore(this);
        try{int font=getResources().getIdentifier("family_round","font",getPackageName());if(font!=0)titleTypeface=getResources().getFont(font);}catch(Exception ignored){}
        reveal = getPreferences(MODE_PRIVATE).getBoolean("reveal_numbers", false);pickupColumns=getPreferences(MODE_PRIVATE).getInt("pickup_columns",2);pickupOnly=getPreferences(MODE_PRIVATE).getBoolean("pickup_only",false);pickupSort=FeedLogic.pickupSort(getPreferences(MODE_PRIVATE).getString("pickup_sort","default"));
        try { config = new FeedTransport.Config(new JSONObject(storage.read("connection"))); } catch (Exception ignored) {}
        try { data = new FeedData(storage.read("feed")); } catch (Exception ignored) {}
        try{dataReadIdentity=storage.read("feed_identity");}catch(Exception ignored){dataReadIdentity=cacheConnectionIdentity();}
        try{JSONObject pending=new JSONObject(storage.read("remote_pending"));String request=pending.optString("request_id","");long deadline=pending.optLong("deadline",0);if(request.matches("[0-9a-f]{32}")&&deadline>System.currentTimeMillis()&&deadline<=System.currentTimeMillis()+REMOTE_TRACK_MS&&connectionBinding().equals(pending.optString("binding"))){remoteRequestId=request;remoteDeadline=deadline;actionNotice="正在核对上次请求的 NAS 回执，不会重复发送查询。";}}catch(Exception ignored){}
        try{JSONObject pending=new JSONObject(storage.read("snapshot_pending"));long deadline=pending.optLong("deadline",0);FeedData.Refresh terminal=new FeedData.Refresh(pending.getJSONObject("refresh"));if(terminal.terminal()&&!terminal.id.isEmpty()&&deadline>0&&deadline<=System.currentTimeMillis()+65000&&readConnectionBinding().equals(pending.optString("binding"))){awaitingSnapshot=terminal;reportedRefresh=terminal;snapshotDeadline=deadline;actionNotice=snapshotNotice();}}catch(Exception ignored){}
        if (saved != null) {
            page=saved.getString("page","pickup");searchQuery=saved.getString("search","");state = saved.getString("state", "in_transit"); placeType = "all";
            placeId = saved.getString("place", ""); phoneId = saved.getString("phone", "");
        }
        render();
    }
    @Override protected void onResume() { super.onResume(); resumed = true; scheduleLockerClock(); if(!remoteRequestId.isEmpty())pollRemoteRefresh();else pullSnapshot(); if(config.configured()){enableUpdateReminders();boolean clicked=getIntent().getBooleanExtra("check_update",false);if(clicked)getIntent().removeExtra("check_update");if(clicked)checkUpdate(true);else autoCheckUpdate(false);} }
    @Override protected void onNewIntent(Intent intent){super.onNewIntent(intent);setIntent(intent);if(intent.getBooleanExtra("check_update",false)){intent.removeExtra("check_update");checkUpdate(true);}}
    private void enableUpdateReminders(){
        UpdateJobService.schedule(this);
        if(android.os.Build.VERSION.SDK_INT>=33&&checkSelfPermission("android.permission.POST_NOTIFICATIONS")!=android.content.pm.PackageManager.PERMISSION_GRANTED&&!getPreferences(MODE_PRIVATE).getBoolean("notification_permission_asked",false)){
            getPreferences(MODE_PRIVATE).edit().putBoolean("notification_permission_asked",true).apply();requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},42);
        }
    }
    @Override protected void onPause() { resumed = false; handler.removeCallbacks(periodicRefresh); handler.removeCallbacks(lockerClockTick); super.onPause(); }
    @Override public void onConfigurationChanged(android.content.res.Configuration next){super.onConfigurationChanged(next);scheduleLayout();}
    @Override public void onMultiWindowModeChanged(boolean active){super.onMultiWindowModeChanged(active);scheduleLayout();}
    private int windowPixels(boolean width){
        if(android.os.Build.VERSION.SDK_INT>=30){android.graphics.Rect bounds=getWindowManager().getCurrentWindowMetrics().getBounds();return width?bounds.width():bounds.height();}
        View decor=getWindow().getDecorView();int measured=width?decor.getWidth():decor.getHeight();
        return measured>0?measured:width?getResources().getDisplayMetrics().widthPixels:getResources().getDisplayMetrics().heightPixels;
    }
    private UiLogic.LayoutPolicy ui(){float density=getResources().getDisplayMetrics().density;return new UiLogic.LayoutPolicy(Math.round((windowPixels(true)-insetLeft-insetRight)/density),Math.round((windowPixels(false)-insetTop-insetBottom)/density),getResources().getConfiguration().fontScale,pickupColumns);}
    private void scheduleLayout(){if(layoutScheduled||destroyed)return;layoutScheduled=true;handler.post(()->{layoutScheduled=false;if(destroyed)return;render();resizeDialog();});}
    private void resizeDialog(){if(openedDialog!=null&&openedDialog.isShowing()){UiLogic.LayoutPolicy layout=ui();openedDialog.getWindow().setLayout(dp(layout.dialogWidth),dp(layout.dialogHeight));}}
    @Override protected void onDestroy() { destroyed = true; refreshChanges.clear(); pendingManualQuery=false; handler.removeCallbacksAndMessages(null); executor.shutdownNow();updateExecutor.shutdownNow(); if (openedDialog != null) openedDialog.dismiss();if(updateDialog!=null)updateDialog.dismiss(); super.onDestroy(); }
    @Override public void onWindowFocusChanged(boolean focus){super.onWindowFocusChanged(focus);if(focus)handler.post(this::maybeOfferAutomaticUpdate);}
    @Override protected void onSaveInstanceState(Bundle out) {
        out.putString("page",page);out.putString("search",searchQuery);out.putString("state", state); out.putString("type", placeType); out.putString("place", placeId); out.putString("phone", phoneId);
        super.onSaveInstanceState(out);
    }
    private int dp(float n) { return (int) (n * getResources().getDisplayMetrics().density + .5f); }
    private LinearLayout column() { LinearLayout view = new LinearLayout(this); view.setOrientation(LinearLayout.VERTICAL); return view; }
    private LinearLayout row() { LinearLayout view = new LinearLayout(this); view.setOrientation(LinearLayout.HORIZONTAL); view.setGravity(Gravity.CENTER_VERTICAL); return view; }
    private LinearLayout.LayoutParams size(int w, int h) { return new LinearLayout.LayoutParams(w, h); }
    private TextView text(String value, int sp, int color, boolean bold) {
        TextView view = new TextView(this); view.setText(value); view.setTextSize(sp); view.setTextColor(VisualStyle.text(color,sp));
        view.setLineSpacing(dp(3), 1);view.setTypeface(bodyTypeface,bold?Typeface.BOLD:Typeface.NORMAL); return view;
    }
    private TextView label(String value,int sp,int color,boolean bold){TextView v=text(value,sp,color,bold);v.setTypeface(titleTypeface,bold?Typeface.BOLD:Typeface.NORMAL);return v;}
    /** Quiet paper accents stay behind content, never on top of a code or product. */
    private final class PaperBackground extends android.graphics.drawable.Drawable {
        final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
        @Override public void draw(Canvas canvas){float w=getBounds().width(),h=getBounds().height();canvas.drawColor(BG);paint.setStyle(Paint.Style.FILL);paint.setColor(VisualStyle.mix(VisualStyle.page(page),BG,.65f));canvas.drawCircle(w+dp(28),dp(145),dp(112),paint);paint.setColor(VisualStyle.mix(VisualStyle.MINT,BG,.45f));canvas.drawCircle(-dp(35),h-dp(165),dp(125),paint);paint.setColor(Color.rgb(242,228,212));for(int i=0;i<3;i++)canvas.drawCircle(w-dp(23+i*11),h-dp(135),dp(1.5f),paint);paint.setStyle(Paint.Style.STROKE);paint.setStrokeWidth(dp(1));paint.setColor(Color.rgb(238,230,212));canvas.drawArc(w-dp(105),dp(43),w+dp(44),dp(196),100,126,false,paint);}
        @Override public void setAlpha(int value){}@Override public void setColorFilter(android.graphics.ColorFilter value){}@Override public int getOpacity(){return android.graphics.PixelFormat.OPAQUE;}
    }
    /** A compact page-colored header, with quiet marks behind the optional 52dp artwork. */
    private final class HeaderBackdrop extends android.graphics.drawable.Drawable {
        final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
        @Override public void draw(Canvas c){float w=getBounds().width(),h=getBounds().height();int tint=VisualStyle.page(page);paint.setStyle(Paint.Style.FILL);paint.setShader(new android.graphics.LinearGradient(0,0,w,h,tint,VisualStyle.mix(tint,BG,.72f),android.graphics.Shader.TileMode.CLAMP));c.drawRect(0,0,w,h,paint);paint.setShader(null);paint.setColor(VisualStyle.mix(tint,Color.WHITE,.38f));c.drawCircle(w-dp(88),-dp(35),dp(80),paint);paint.setColor(VisualStyle.mix(tint,TEAL,.09f));for(int i=0;i<3;i++)c.drawCircle(w-dp(117+i*12),h-dp(6),dp(1.3f),paint);}
        @Override public void setAlpha(int value){}@Override public void setColorFilter(android.graphics.ColorFilter value){}@Override public int getOpacity(){return android.graphics.PixelFormat.OPAQUE;}
    }
    private GradientDrawable venueSurface(FeedData.Parcel p){int tint=VisualStyle.venue(p.group());GradientDrawable surface=new GradientDrawable(GradientDrawable.Orientation.TL_BR,new int[]{tint,VisualStyle.mix(tint,VisualStyle.MILK,.32f)});surface.setCornerRadius(dp(18));surface.setStroke(dp(1),VisualStyle.mix(tint,INK,.12f));return surface;}
    private final class PaperCard extends android.graphics.drawable.Drawable {
        final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
        @Override public void draw(Canvas c){float w=getBounds().width(),h=getBounds().height();android.graphics.RectF r=new android.graphics.RectF(dp(.5f),dp(.5f),w-dp(.5f),h-dp(.5f));paint.setStyle(Paint.Style.FILL);paint.setColor(Color.WHITE);c.drawRoundRect(r,dp(24),dp(24),paint);paint.setStyle(Paint.Style.STROKE);paint.setStrokeWidth(dp(1));paint.setColor(LINE);c.drawRoundRect(r,dp(24),dp(24),paint);paint.setStyle(Paint.Style.FILL);paint.setColor(Color.rgb(255,233,211));c.save();c.rotate(-7,w-dp(44),dp(8));c.drawRoundRect(w-dp(63),dp(5),w-dp(26),dp(11),dp(3),dp(3),paint);c.restore();}
        @Override public void setAlpha(int value){}@Override public void setColorFilter(android.graphics.ColorFilter value){}@Override public int getOpacity(){return android.graphics.PixelFormat.TRANSLUCENT;}
    }
    private GradientDrawable shape(int fill, int stroke, int radius) {
        GradientDrawable drawable = new GradientDrawable(); drawable.setColor(fill); drawable.setCornerRadius(dp(radius));
        if (stroke != 0) drawable.setStroke(dp(1), stroke); return drawable;
    }
    private void gap(LinearLayout parent, int height) { View v = new View(this); parent.addView(v, size(1, dp(height))); }
    private Button button(String value, boolean selected, View.OnClickListener click) {
        Button view = new Button(this); view.setText(value); view.setTextSize(16); view.setTypeface(titleTypeface);view.setAllCaps(false); view.setMinHeight(dp(Math.max(46,ui().controlHeight)));
        view.setMinimumWidth(0); view.setPadding(dp(13), dp(8), dp(13), dp(8)); view.setElevation(0);
        view.setTextColor(selected ? Color.WHITE : INK); view.setBackground(shape(selected ? TEAL : Color.WHITE, selected ? 0 : LINE, 17));
        view.setOnClickListener(click);InteractionFeedback.apply(view); return view;
    }
    private void toggleNumbers() {
        reveal = !reveal; getPreferences(MODE_PRIVATE).edit().putBoolean("reveal_numbers", reveal).apply(); render();
    }
    private EyeButton eye() {
        EyeButton view = new EyeButton(this); view.setContentDescription(reveal ? "隐藏完整手机号" : "显示完整手机号");
        view.setOnClickListener(v -> {InteractionFeedback.selection(v);toggleNumbers();}); return view;
    }
    private final class EyeButton extends View {
        final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        EyeButton(Context context) { super(context); setBackground(shape(Color.WHITE, LINE, 13)); setFocusable(true); setClickable(true); }
        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas); canvas.save(); canvas.translate(getWidth() / 2f, getHeight() / 2f); canvas.scale(dp(1), dp(1));
            paint.setColor(TEAL); paint.setStyle(Paint.Style.STROKE); paint.setStrokeWidth(1.8f);
            Path path = new Path(); path.moveTo(-11,0); path.cubicTo(-5,-11,5,-11,11,0); path.cubicTo(5,11,-5,11,-11,0);
            canvas.drawPath(path, paint); canvas.drawCircle(0,0,3.6f,paint);
            if (!reveal) { paint.setColor(Color.WHITE); paint.setStrokeWidth(4); canvas.drawLine(-10,10,10,-10,paint); paint.setColor(TEAL); paint.setStrokeWidth(1.8f); canvas.drawLine(-10,10,10,-10,paint); }
            canvas.restore();
        }
    }
    private android.graphics.drawable.Drawable icon(String name,int color){
        int id=getResources().getIdentifier("ic_ui_"+name.replace('-','_'),"drawable",getPackageName());
        android.graphics.drawable.Drawable image=getDrawable(id).mutate();image.setTint(color);return image;
    }
    private android.widget.ImageView image(String name,int color){android.widget.ImageView v=new android.widget.ImageView(this);v.setImageDrawable(icon(name,color));v.setScaleType(android.widget.ImageView.ScaleType.CENTER_INSIDE);return v;}
    private View iconButton(String name,String label,View.OnClickListener click){
        android.widget.ImageView v=image(name,TEAL);v.setPadding(dp(11),dp(11),dp(11),dp(11));v.setBackground(shape(Color.WHITE,0,18));v.setContentDescription(label);v.setFocusable(true);v.setOnClickListener(click);return v;
    }
    private void navigate(String next){page=next;render();}
    private void render() {
        if(page.equals("pickup"))reconcilePickupPlace();
        if(parcelScroll!=null)pageScroll.put(renderedPage,parcelScroll.getScrollY());renderedPage=page;
        root=column();root.setBackground(new PaperBackground());getWindow().setStatusBarColor(VisualStyle.page(page));getWindow().setNavigationBarColor(BG);
        root.setOnApplyWindowInsetsListener((view,insets)->{int left=insets.getSystemWindowInsetLeft(),right=insets.getSystemWindowInsetRight(),top=insets.getSystemWindowInsetTop(),bottom=insets.getSystemWindowInsetBottom();boolean changed=left!=insetLeft||right!=insetRight||top!=insetTop;insetLeft=left;insetRight=right;insetTop=top;insetBottom=bottom;view.setPadding(left,top,right,bottom);if(changed&&root==view)scheduleLayout();return insets;});
        root.addOnLayoutChangeListener((view,l,t,r,b,ol,ot,or,ob)->{if(root!=view)return;int width=r-l,height=b-t;boolean changed=lastLayoutWidth>0&&(width!=lastLayoutWidth||height!=lastLayoutHeight);boolean typing=getCurrentFocus() instanceof android.widget.EditText&&width==lastLayoutWidth;lastLayoutWidth=width;lastLayoutHeight=height;if(changed&&!typing)scheduleLayout();});
        UiLogic.LayoutPolicy layout=ui();
        LinearLayout header=row();header.setTag("page-colored-header");header.setBackground(new HeaderBackdrop());header.setPadding(dp(20),dp(10),dp(16),dp(8));LinearLayout titles=column();
        String title=page.equals("pickup")?(layout.shortTitle?"取件":"一起取快递"):page.equals("logistics")?(layout.shortTitle?"物流":"物流小本"):page.equals("family")?(layout.shortTitle?"家人":"我的家人"):"我的";
        TextView heading=text(title,26,INK,true);heading.setMaxLines(1);heading.setEllipsize(android.text.TextUtils.TruncateAt.END);heading.setTypeface(titleTypeface,Typeface.BOLD);LinearLayout titleLine=row();titleLine.addView(heading,new LinearLayout.LayoutParams(0,-2,1));
        int pal=getResources().getIdentifier("parcel_pal","drawable",getPackageName());if(pal!=0&&layout.fontScale<=1.15f&&layout.width>=360&&!layout.shortWindow){android.widget.ImageView accent=new android.widget.ImageView(this);accent.setImageResource(pal);accent.setScaleType(android.widget.ImageView.ScaleType.FIT_CENTER);accent.setContentDescription("包裹伙伴插画");LinearLayout.LayoutParams accentSize=size(dp(52),dp(52));accentSize.leftMargin=dp(4);titleLine.addView(accent,accentSize);}titles.addView(titleLine);
        freshness=text(freshnessText(),14,lastError.isEmpty()?MUTED:RED,false);freshness.setMaxLines(1);freshness.setEllipsize(android.text.TextUtils.TruncateAt.END);if(!layout.shortWindow)titles.addView(freshness);else heading.setTextSize(22);
        boolean inlineFilters=page.equals("pickup")&&layout.shortWindow&&layout.width>=560;header.addView(titles,new LinearLayout.LayoutParams(0,-2,inlineFilters?.8f:1));if(inlineFilters){LinearLayout quick=column();header.addView(quick,new LinearLayout.LayoutParams(0,-2,2.3f));addPickupFilters(quick);}header.addView(eye(),size(dp(44),dp(44)));
        refreshButton=button("",false,v->onRefreshButton());refreshButton.setPadding(dp(10),dp(10),dp(10),dp(10));refreshButton.setMinWidth(0);refreshButton.setMinimumWidth(0);refreshButton.setContentDescription("联网查询平台并同步清单");refreshButton.setCompoundDrawablesWithIntrinsicBounds(icon("refresh-cw",TEAL),null,null,null);refreshButton.setTooltipText(refreshButton.getContentDescription());refreshButton.setEnabled(!loading&&!activeQuery());
        android.widget.FrameLayout refreshFrame=new android.widget.FrameLayout(this);refreshFrame.addView(refreshButton,new android.widget.FrameLayout.LayoutParams(-1,-1));refreshSpinner=new android.widget.ProgressBar(this);refreshSpinner.setIndeterminateTintList(android.content.res.ColorStateList.valueOf(TEAL));refreshSpinner.setContentDescription("正在处理，请稍候");refreshSpinner.setTag("refresh-loading");refreshFrame.addView(refreshSpinner,new android.widget.FrameLayout.LayoutParams(dp(25),dp(25),Gravity.CENTER));updateRefreshFeedback();
        LinearLayout.LayoutParams refreshSize=size(dp(44),dp(44));refreshSize.leftMargin=dp(7);header.addView(refreshFrame,refreshSize);root.addView(header);
        if(page.equals("pickup")&&!inlineFilters)addPickupFilters(root);
        if(page.equals("logistics"))addLogisticsFilters(root);
        if(page.equals("family"))addFamilyFilters(root);
        ScrollView scroll=new ScrollView(this);parcelScroll=scroll;scroll.setFillViewport(true);scroll.setClipToPadding(false);body=column();body.setPadding(dp(16),dp(6),dp(16),dp(20));scroll.addView(body);root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        addReadNotice(body);if(page.equals("pickup"))renderParcels();else if(page.equals("logistics"))renderLogistics();else if(page.equals("family"))renderFamily();else renderMine();
        addBottomNavigation();InteractionFeedback.applyTree(root);setContentView(root);final int y=pageScroll.getOrDefault(page,0);scroll.post(()->scroll.scrollTo(0,y));handler.post(this::maybeOfferAutomaticUpdate);
    }
    private void updateRefreshFeedback(){boolean busy=loading||activeQuery();if(refreshButton!=null){refreshButton.setEnabled(!busy);refreshButton.setVisibility(busy?View.INVISIBLE:View.VISIBLE);}if(refreshSpinner!=null){refreshSpinner.setVisibility(busy?View.VISIBLE:View.GONE);refreshSpinner.setContentDescription(requestingQuery?"正在发送平台查询请求":snapshotSyncActive()?"查询结束，正在同步清单":activeQuery()?"NAS 正在查询，尚未完成":"正在更新清单");}}
    private void addBottomNavigation(){
        LinearLayout bar=row();bar.setPadding(dp(7),dp(7),dp(7),dp(8));bar.setBackground(shape(VisualStyle.MILK,LINE,0));
        String[] pages={"pickup","logistics","family","mine"},labels={"取件","物流","家人","我的"},icons={"package","truck","users-round","user-round"};
        for(int i=0;i<pages.length;i++){final String next=pages[i];boolean selected=page.equals(next);LinearLayout item=column();item.setGravity(Gravity.CENTER);if(ui().shortWindow)item.setOrientation(LinearLayout.HORIZONTAL);item.setMinimumHeight(dp(48));item.setPadding(dp(2),dp(5),dp(2),dp(4));item.setBackground(shape(selected?VisualStyle.page(next):Color.TRANSPARENT,0,20));item.setContentDescription(labels[i]+"页面");item.setOnClickListener(v->{InteractionFeedback.selection(v);navigate(next);});item.setFocusable(true);
            android.widget.FrameLayout mark=new android.widget.FrameLayout(this);android.widget.ImageView navImage=image(icons[i],selected?TEAL:MUTED);mark.addView(navImage,new android.widget.FrameLayout.LayoutParams(dp(24),dp(24),Gravity.CENTER));if(next.equals("family")&&hasIssues()){View dot=new View(this);dot.setBackground(shape(Color.rgb(202,124,45),0,5));android.widget.FrameLayout.LayoutParams dotSize=new android.widget.FrameLayout.LayoutParams(dp(6),dp(6),Gravity.TOP|Gravity.RIGHT);mark.addView(dot,dotSize);}LinearLayout.LayoutParams markSize=size(dp(34),dp(25));markSize.gravity=Gravity.CENTER_HORIZONTAL;item.addView(mark,markSize);TextView label=text(labels[i],14,selected?TEAL:MUTED,selected);label.setGravity(Gravity.CENTER);label.setTextAlignment(View.TEXT_ALIGNMENT_CENTER);label.setTypeface(titleTypeface,selected?Typeface.BOLD:Typeface.NORMAL);label.setSingleLine(true);item.addView(label,size(ui().shortWindow?-2:-1,-2));LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);lp.leftMargin=dp(3);lp.rightMargin=dp(3);bar.addView(item,lp);}
        root.addView(bar);
    }
    private boolean hasIssues(){if(data==null)return false;for(JSONObject a:data.accounts)if(UiLogic.familyNeedsAttention(a))return true;return false;}
    private List<UiLogic.PickupPlace> pickupPlaces(){return data==null?new ArrayList<>():UiLogic.pickupPlaces(data.parcels,phoneId);}
    private void reconcilePickupPlace(){
        placeType="all";if(data==null||placeId.isEmpty())return;
        for(UiLogic.PickupPlace place:pickupPlaces())if(place.id.equals(placeId))return;
        placeId="";Toast.makeText(this,"当前筛选下该取件点已不在清单，已显示全部取件点",Toast.LENGTH_LONG).show();
    }
    private void addPickupFilters(LinearLayout parent){
        LinearLayout filters=row();filters.setPadding(dp(parent==root?16:2),dp(3),dp(parent==root?16:2),dp(5));
        HorizontalScrollView rail=new HorizontalScrollView(this);rail.setTag("pickup-place-rail");rail.setHorizontalScrollBarEnabled(false);rail.setClipToPadding(false);rail.setContentDescription("左右滑动选择取件点");LinearLayout chips=row();chips.setGravity(Gravity.CENTER_VERTICAL);List<UiLogic.PickupPlace> places=pickupPlaces();int count=0;for(UiLogic.PickupPlace place:places)count+=place.count;
        addPickupPlaceChip(chips,"","全部",count);for(UiLogic.PickupPlace place:places)addPickupPlaceChip(chips,place.id,place.name,place.count);rail.addView(chips);LinearLayout.LayoutParams locationSize=new LinearLayout.LayoutParams(0,-2,1);locationSize.rightMargin=dp(5);filters.addView(rail,locationSize);rail.post(()->{View chosen=chips.findViewWithTag("pickup-place:"+placeId);if(chosen!=null){int x=Math.max(0,chosen.getLeft()-(rail.getWidth()-chosen.getWidth())/2);rail.scrollTo(x,0);}});
        filters.addView(iconButton("sliders-horizontal","筛选家人、显示与排序",v->showFilters()),size(dp(44),dp(44)));LinearLayout.LayoutParams layoutSize=size(dp(44),dp(44));layoutSize.leftMargin=dp(5);ColumnToggle columns=new ColumnToggle(this);columns.setContentDescription(pickupColumns==2?"切换到单列":"切换到双列");columns.setTooltipText(columns.getContentDescription());columns.setOnClickListener(v->{InteractionFeedback.selection(v);pickupColumns=pickupColumns==2?1:2;getPreferences(MODE_PRIVATE).edit().putInt("pickup_columns",pickupColumns).apply();if(pickupColumns==2&&effectiveColumns()==1)Toast.makeText(this,"已记住双列偏好；当前字号或窗口宽度使用单列保护完整信息",Toast.LENGTH_LONG).show();resetScroll();render();});filters.addView(columns,layoutSize);parent.addView(filters);
        if(pickupColumns==2&&effectiveColumns()==1){TextView note=text("已记住双列 · 当前字号/宽度采用单列",13,MUTED,false);note.setPadding(dp(18),0,dp(18),dp(4));parent.addView(note);}
        if(!phoneId.isEmpty()){TextView selected=text(selectedFilterCaption()+"  ×",14,TEAL,true);selected.setPadding(dp(20),dp(5),dp(20),dp(8));selected.setMinHeight(dp(44));selected.setGravity(Gravity.CENTER_VERTICAL);selected.setOnClickListener(v->{phoneId="";resetScroll();render();});parent.addView(selected);}
    }
    private void addPickupPlaceChip(LinearLayout chips,String id,String name,int count){
        boolean selected=placeId.equals(id);LinearLayout chip=row();chip.setGravity(Gravity.CENTER);chip.setPadding(dp(10),dp(6),dp(10),dp(6));chip.setMinimumHeight(dp(ui().controlHeight));chip.setMinimumWidth(dp(id.isEmpty()?66:88));chip.setBackground(shape(selected?TEAL:VisualStyle.MILK,selected?VisualStyle.DEEP_TEAL:LINE,14));chip.setTag("pickup-place:"+id);chip.setSelected(selected);chip.setFocusable(true);String description=name+"，"+count+" 件";chip.setContentDescription(description+(selected?"，已选择":""));chip.setTooltipText(description);chip.setOnLongClickListener(v->{Toast.makeText(this,description,Toast.LENGTH_LONG).show();return true;});
        TextView title=text(name,14,selected?Color.WHITE:INK,selected);title.setMaxWidth(dp(Math.max(80,Math.min(148,ui().width-190))));title.setMaxLines(2);title.setEllipsize(android.text.TextUtils.TruncateAt.END);title.setGravity(Gravity.CENTER);chip.addView(title);TextView number=text(String.valueOf(count),13,selected?Color.WHITE:VisualStyle.DEEP_TEAL,true);number.setGravity(Gravity.CENTER);number.setMinWidth(dp(20));number.setPadding(dp(3),dp(1),dp(3),dp(1));number.setBackground(shape(selected?VisualStyle.DEEP_TEAL:MINT,0,7));number.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);LinearLayout.LayoutParams numberSize=size(-2,-2);numberSize.leftMargin=dp(5);chip.addView(number,numberSize);if(selected){TextView check=text("✓",14,Color.WHITE,true);check.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);LinearLayout.LayoutParams mark=size(-2,-2);mark.leftMargin=dp(5);chip.addView(check,mark);}chip.setOnClickListener(v->{InteractionFeedback.selection(v);placeId=id;placeType="all";resetScroll();render();});LinearLayout.LayoutParams lp=size(-2,-2);lp.rightMargin=dp(6);chips.addView(chip,lp);
    }
    private int effectiveColumns(){return ui().pickupColumns;}
    private final class ColumnToggle extends View{final Paint p=new Paint(3);ColumnToggle(Context c){super(c);setBackground(shape(Color.WHITE,LINE,14));setFocusable(true);setClickable(true);}protected void onDraw(Canvas c){c.save();c.translate(getWidth()/2f,getHeight()/2f);p.setStyle(Paint.Style.STROKE);p.setColor(TEAL);p.setStrokeWidth(dp(1.6f));if(pickupColumns==2){c.drawRoundRect(-dp(10),-dp(8),-dp(2),dp(8),dp(2),dp(2),p);c.drawRoundRect(dp(2),-dp(8),dp(10),dp(8),dp(2),dp(2),p);}else c.drawRoundRect(-dp(9),-dp(8),dp(9),dp(8),dp(2),dp(2),p);c.restore();}}
    private String selectedFilterCaption(){if(!phoneId.isEmpty()&&data!=null)for(FeedData.Phone p:data.phones)if(p.id.equals(phoneId))return p.owner+" "+FeedLogic.displayPhone(p.number,"",reveal);return "所选家人";}
    private void showFilters(){
        DialogSheet s=sheet("取件筛选与显示");LinearLayout c=s.content;final String[] choices={phoneId,pickupOnly?"pickup":"normal",pickupSort};
        c.addView(text("按家人",18,INK,true));gap(c,9);List<String> ids=new ArrayList<>(),names=new ArrayList<>();ids.add("");names.add("全部家人");if(data!=null)for(FeedData.Phone p:data.phones){ids.add(p.id);names.add(p.owner+" · "+FeedLogic.displayPhone(p.number,"",reveal));}
        LinearLayout pr=row();spinner(pr,names,Math.max(0,ids.indexOf(phoneId)),i->choices[0]=ids.get(i));c.addView(pr);gap(c,17);
        c.addView(label("显示",18,INK,true));gap(c,7);LinearLayout display=row();spinner(display,java.util.Arrays.asList("普通卡片","取件模式 · 码和手机号"),pickupOnly?1:0,i->choices[1]=i==1?"pickup":"normal");c.addView(display);gap(c,17);
        c.addView(label("店内排序",18,INK,true));gap(c,7);List<String> modes=java.util.Arrays.asList("default","phone","code","deadline");LinearLayout order=row();spinner(order,java.util.Arrays.asList("默认 · 滞留优先","手机号分组","取件码数字顺序","即将到时 · 参考倒计时"),Math.max(0,modes.indexOf(pickupSort)),i->choices[2]=modes.get(i));c.addView(order);gap(c,8);c.addView(text("手机号分组沿用家人顺序；数字码按每一段数值排列。到时排序仅参考可靠倒计时，不代表已收费或滞留。",14,MUTED,false));gap(c,19);
        c.addView(button("应用",true,v->{phoneId=choices[0];pickupOnly=choices[1].equals("pickup");pickupSort=FeedLogic.pickupSort(choices[2]);getPreferences(MODE_PRIVATE).edit().putBoolean("pickup_only",pickupOnly).putString("pickup_sort",pickupSort).apply();resetScroll();s.dialog.dismiss();render();}));gap(c,9);c.addView(button("清除家人和地点筛选",false,v->{phoneId="";placeId="";placeType="all";resetScroll();s.dialog.dismiss();render();}));
    }
    private void resetScroll(){if(parcelScroll!=null)parcelScroll.scrollTo(0,0);pageScroll.put(page,0);}
    private String freshnessText(){
        if(loading)return data==null?"正在连接家里…":requestingQuery?"正在请求查询…":"正在更新清单…";
        if(!lastError.isEmpty())return ReadFeedback.caption(readFailureCode,data!=null,data==null?"":shortTime(data.generatedAt));
        if(!cacheWarning.isEmpty())return "已连接 · 本机缓存未保存";
        if(snapshotSyncActive())return "查询已结束 · 清单同步中";
        if(data==null)return "首次在家 Wi-Fi 配对";
        return (channel.equals("本机保存")?"上次保存":localChannel()?"家中直连":"飞牛远程")+" · "+shortTime(data.generatedAt)+(stale(data.generatedAt)?" · 较旧":"清单");
    }
    private void setReadError(String code){readFailureCode=ReadFeedback.normalize(code);lastError=ReadFeedback.reason(readFailureCode);}
    private void clearReadError(){readFailureCode="";lastError="";}
    private void addReadNotice(LinearLayout host){
        if(lastError.isEmpty()&&cacheWarning.isEmpty())return;
        String code=lastError.isEmpty()?"cache":readFailureCode;
        TextView notice=text(ReadFeedback.caption(code,data!=null,data==null?"":shortTime(data.generatedAt))+"  ›",14,Color.rgb(137,84,30),true);
        notice.setTag("read-connection-notice");notice.setMinHeight(dp(44));notice.setGravity(Gravity.CENTER_VERTICAL);notice.setPadding(dp(10),dp(7),dp(10),dp(7));notice.setBackground(shape(PEACH,LINE,12));
        notice.setOnClickListener(v->{DialogSheet s=sheet(ReadFeedback.title(code));s.content.addView(text(ReadFeedback.reason(code),16,INK,false));gap(s.content,10);s.content.addView(text(data==null?"尚未取得清单":"继续显示清单  "+time(data.generatedAt),15,MUTED,false));gap(s.content,10);s.content.addView(button("连接与设置",false,x->{s.dialog.dismiss();showSettings();}));});
        host.addView(notice);gap(host,6);
    }
    private String shortTime(String value){String t=time(value);return t.length()>16?t.substring(5,16):t;}
    private boolean localChannel(){return "家中直连".equals(channel);}
    private boolean remoteActive(){return !remoteRequestId.isEmpty()&&System.currentTimeMillis()<remoteDeadline;}
    private boolean activeQuery(){return remoteActive()||snapshotSyncActive()||(!activeRefreshId.isEmpty()&&android.os.SystemClock.elapsedRealtime()<activeRefreshDeadline&&(reportedRefresh==null||!reportedRefresh.terminal()));}
    private boolean snapshotSyncActive(){return awaitingSnapshot!=null&&System.currentTimeMillis()<snapshotDeadline;}
    private String refreshButtonLabel(){return "";}
    private boolean matchesState(FeedData.Parcel p,String next){return UiLogic.logisticsState(p,next);}
    private int count(String next){if(data==null)return 0;int result=0;for(FeedData.Parcel p:data.parcels)if(matchesState(p,next)&&(phoneId.isEmpty()||p.recipientIds.contains(phoneId)))result++;return result;}
    interface Selected {void select(int index);}
    private void spinner(LinearLayout parent,List<String> labels,int selected,Selected callback){Spinner view=new Spinner(this);ArrayAdapter<String> adapter=new ArrayAdapter<String>(this,android.R.layout.simple_spinner_item,labels){@Override public View getView(int pos,View recycled,ViewGroup p){TextView t=(TextView)super.getView(pos,recycled,p);t.setTextSize(16);t.setTextColor(INK);return t;}};adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);view.setAdapter(adapter);view.setSelection(Math.max(0,selected),false);view.setBackground(shape(Color.WHITE,LINE,16));view.setContentDescription(labels.get(Math.max(0,selected)));view.setOnItemSelectedListener(new android.widget.AdapterView.OnItemSelectedListener(){public void onItemSelected(android.widget.AdapterView<?> p,View item,int position,long id){callback.select(position);}public void onNothingSelected(android.widget.AdapterView<?> p){}});parent.addView(view,new LinearLayout.LayoutParams(0,dp(52),1));}
    private void renderParcels(){
        if(data==null){emptyState(body,"快递小家，准备好了","在家连一次 Wi-Fi，以后出门打开就能看。断网时也保留上次清单。");body.addView(button("一键连接家里的 NAS",true,v->pair()));gap(body,10);body.addView(button("已有连接文件？点此导入",false,v->importConnection()));return;}
        int pickupIssues=UiLogic.pickupAttentionCount(data);if(pickupIssues>0){TextView alert=text("可能影响取件 · "+pickupIssues+" 项提醒  ›",14,VisualStyle.DEEP_TEAL,true);alert.setTag("pickup-attention-entry");alert.setMinHeight(dp(44));alert.setGravity(Gravity.CENTER_VERTICAL);alert.setPadding(dp(10),dp(3),dp(10),dp(3));alert.setBackground(shape(PEACH,LINE,12));alert.setOnClickListener(v->{navigate("mine");showAttention();});body.addView(alert);gap(body,5);}
        addCompactProgress(body);
        List<FeedData.Parcel> current=new ArrayList<>(),missing=new ArrayList<>();int reviewCount=0,recordCount=0;
        for(FeedData.Parcel p:data.parcels){if(!placeId.isEmpty()&&!p.group().equals(placeId))continue;if(!phoneId.isEmpty()&&!p.recipientIds.contains(phoneId))continue;String action=UiLogic.pickupAction(p);if(action.equals("ready"))current.add(p);else if(action.equals("code_missing"))missing.add(p);else if(UiLogic.logisticsState(p,"other"))reviewCount++;else if(UiLogic.pickupRecord(p))recordCount++;}
        current.sort((a,b)->{int result=a.location().compareTo(b.location());if(result!=0)return result;result=Boolean.compare(b.retained,a.retained);return result==0?FeedLogic.compareCodes(a.code,b.code):result;});
        TextView counts=text("明确待取 "+(current.size()+missing.size())+" 件",14,MUTED,false);counts.setTag("pickup-count-summary");counts.setPadding(dp(3),dp(1),dp(3),dp(7));LinearLayout pickupTools=row();pickupTools.setGravity(Gravity.CENTER_VERTICAL);pickupTools.addView(counts,new LinearLayout.LayoutParams(0,-2,1));
        TextView mode=text(pickupOnly?"取件码 ⇄":"商品卡片 ⇄",14,TEAL,true);mode.setTag("pickup-mode-toggle");mode.setContentDescription(pickupOnly?"当前取件模式，切换到商品卡片":"当前商品卡片，切换到取件模式");mode.setPadding(dp(12),dp(5),dp(12),dp(5));mode.setMinHeight(dp(36));mode.setGravity(Gravity.CENTER);mode.setBackground(shape(MINT,LINE,12));mode.setOnClickListener(v->{InteractionFeedback.selection(v);pickupOnly=!pickupOnly;getPreferences(MODE_PRIVATE).edit().putBoolean("pickup_only",pickupOnly).apply();resetScroll();render();});pickupTools.addView(mode);Button addPickup = button("添加码", false, v -> showManualPickup());
        addPickup.setContentDescription("添加取件码");
        LinearLayout.LayoutParams addSize = new LinearLayout.LayoutParams(-2, dp(44));
        addSize.leftMargin = dp(6);
        pickupTools.addView(addPickup, addSize);
        body.addView(pickupTools);gap(body,4);
        if(current.isEmpty()&&missing.isEmpty()){emptyState(body,"本次未查到明确待取",!lastError.isEmpty()?ReadFeedback.caption(readFailureCode,true,shortTime(data.generatedAt))+"，未据此认定没有待取包裹。":"已取得的物流和旧收件记录保留在物流小本。");addPickupRecordLinks(reviewCount,recordCount);return;}
        current.addAll(missing);renderPickupGroups(current);addPickupRecordLinks(reviewCount,recordCount);
    }
    private void addPickupRecordLinks(int review,int records){
        if(review>0){TextView entry=text("状态待核对 "+review+" 条 · 查看来源  ›",14,Color.rgb(137,84,30),true);entry.setTag("pickup-review-entry");entry.setMinHeight(dp(44));entry.setGravity(Gravity.CENTER_VERTICAL);entry.setOnClickListener(v->{openFilteredLogistics("other");});body.addView(entry);}
        if(records>0){TextView entry=text("查看收件记录 "+records+" 条  ›",14,MUTED,false);entry.setTag("pickup-records-entry");entry.setMinHeight(dp(44));entry.setGravity(Gravity.CENTER_VERTICAL);entry.setOnClickListener(v->{openFilteredLogistics("history");});body.addView(entry);}
    }
    private void renderPickupGroups(List<FeedData.Parcel> current){
        Map<String,List<FeedData.Parcel>> groups=new LinkedHashMap<>();for(FeedData.Parcel p:current)groups.computeIfAbsent(p.group(),key->new ArrayList<>()).add(p);
        for(List<FeedData.Parcel> group:groups.values()){
            locationHeading(group.get(0).location());UiLogic.sortPickup(group,pickupSort,data.phones);
            if(pickupSort.equals("phone")){Map<String,List<FeedData.Parcel>> people=new LinkedHashMap<>();for(FeedData.Parcel p:group)people.computeIfAbsent(UiLogic.pickupPhoneId(p,data.phones),key->new ArrayList<>()).add(p);for(Map.Entry<String,List<FeedData.Parcel>> person:people.entrySet()){String caption="其他号码 · 以平台显示为准";for(FeedData.Phone phone:data.phones)if(phone.id.equals(person.getKey()))caption=(phone.owner.isEmpty()?"家人":phone.owner)+" · "+FeedLogic.displayPhone(phone.number,"",reveal);TextView heading=text(caption,14,TEAL,true);heading.setPadding(dp(3),dp(3),dp(3),dp(5));body.addView(heading);renderPickupCards(person.getValue());}}
            else renderPickupCards(group);
        }
    }
    private void renderPickupCards(List<FeedData.Parcel> group){
        if(effectiveColumns()==2){List<FeedData.Parcel> compact=new ArrayList<>();for(FeedData.Parcel p:group){if(p.code.length()>(pickupOnly?10:12)){addTwoColumnCards(compact);compact.clear();body.addView(pickupCard(p));gap(body,8);}else compact.add(p);}addTwoColumnCards(compact);}
        else for(FeedData.Parcel p:group){body.addView(pickupCard(p));gap(body,8);}
    }
    private void addTwoColumnCards(List<FeedData.Parcel> parcels){
        for(int i=0;i<parcels.size();i+=2){LinearLayout pair=row();pair.setTag("pickup-pair-row");pair.setGravity(Gravity.TOP);pair.addView(pickupCard(parcels.get(i),true),new LinearLayout.LayoutParams(0,-2,1));LinearLayout.LayoutParams right=new LinearLayout.LayoutParams(0,-2,1);right.leftMargin=dp(8);if(i+1<parcels.size())pair.addView(pickupCard(parcels.get(i+1),true),right);else pair.addView(new View(this),right);body.addView(pair);gap(body,8);}
    }
    private void locationHeading(String location){LinearLayout h=row();h.setPadding(dp(3),dp(7),dp(3),dp(9));h.addView(image("map-pin",TEAL),size(dp(19),dp(23)));TextView t=text(location,16,INK,true);LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);lp.leftMargin=dp(6);h.addView(t,lp);body.addView(h);}
    private LinearLayout pickupCard(FeedData.Parcel p){
        return pickupCard(p,false);
    }
    private LinearLayout pickupCard(FeedData.Parcel p,boolean compact){
        if(pickupOnly)return pickupOnlyCard(p,compact);
        LinearLayout c=column();c.setPadding(dp(compact?10:12),dp(10),dp(compact?10:12),dp(8));c.setBackground(venueSurface(p));c.setOnClickListener(v->showParcel(p));c.setContentDescription("查看包裹详情");
        String title=UiLogic.productTitle(p);TextView name=text(title,compact?14:16,title.equals(UiLogic.MISSING_PRODUCT)?MUTED:INK,!title.equals(UiLogic.MISSING_PRODUCT));name.setContentDescription("商品："+title);
        if(!p.thumbnail.isEmpty()){
            if(title.equals(UiLogic.MISSING_PRODUCT))name.setText("商品预览");
            LinearLayout product=new LinearLayout(this);product.setGravity(Gravity.CENTER_VERTICAL);
            android.widget.ImageView image=new android.widget.ImageView(this);image.setScaleType(android.widget.ImageView.ScaleType.FIT_CENTER);image.setContentDescription("商品缩略图，点击放大");image.setBackground(shape(Color.rgb(241,245,249),0,8));
            LinearLayout.LayoutParams size=new LinearLayout.LayoutParams(dp(48),dp(48));size.setMargins(0,0,dp(9),0);product.addView(image,size);product.addView(name,new LinearLayout.LayoutParams(0,-2,1));
            image.setOnClickListener(v->{DialogSheet preview=sheet("商品预览");android.widget.ImageView larger=new android.widget.ImageView(this);larger.setScaleType(android.widget.ImageView.ScaleType.FIT_CENTER);larger.setContentDescription("平台商品图");preview.content.addView(larger,new LinearLayout.LayoutParams(-1,dp(220)));ProductImages.load(larger,p.thumbnail);preview.content.addView(text(title.equals(UiLogic.MISSING_PRODUCT)?"平台未提供商品名称，图片仅作商品参考。":title,15,INK,false));});
            ProductImages.load(image,p.thumbnail);c.addView(product);
        }else c.addView(name);gap(c,4);
        c.addView(parcelIdentity(p,compact));gap(c,5);if(UiLogic.uncertainPickup(p))addUncertainPickupCaption(c,p,compact);else c.addView(pickupCode(p,compact));
        if(!UiLogic.uncertainPickup(p)&&!p.verificationLabel.isEmpty()){TextView uncertain=text(p.verificationLabel,13,Color.rgb(137,84,30),true);uncertain.setPadding(0,dp(4),0,0);c.addView(uncertain);}
        LinearLayout footer=row();footer.setMinimumHeight(dp(30));TextView carrier=text((p.carrier.isEmpty()?"包裹":p.carrier)+(p.sourceCount>1?" · "+p.sourceCount+"来源":""),compact?13:14,MUTED,false);footer.addView(carrier,new LinearLayout.LayoutParams(0,-2,1));android.widget.ImageView detail=image("chevron-right",MUTED);detail.setContentDescription("查看包裹详情");detail.setOnClickListener(v->showParcel(p));footer.addView(detail,size(dp(24),dp(28)));c.addView(footer);
        if(sourceIssue(p)){TextView sources=text(sourceSummary(p),13,Color.rgb(137,84,30),false);sources.setPadding(0,dp(3),0,dp(2));sources.setContentDescription("查看包裹来源说明");sources.setOnClickListener(v->showSourceDetails(p));c.addView(sources);}return c;
    }
    private static final class PickupPhone {final FeedData.Parcel parcel;PickupPhone(FeedData.Parcel p){parcel=p;}}
    private String pickupPhone(FeedData.Parcel p){String number=FeedLogic.displayPhone(p.fullPhone,p.phone,reveal);return number+(p.phoneKind.equals("account")?"（查询账号）":p.phoneKind.equals("ambiguous")?"（待核对）":"");}
    private LinearLayout parcelIdentity(FeedData.Parcel parcel, boolean compact) {
        LinearLayout identity = column();
        identity.addView(text(parcel.owner.isEmpty() ? "收件人待确认" : parcel.owner, compact ? 13 : 15, INK, true));
        TextView number = text(pickupPhone(parcel), compact ? 13 : 14, VisualStyle.PHONE_INK, false);
        number.setTag(new PickupPhone(parcel));
        number.setFontFeatureSettings("tnum");
        identity.addView(number);
        return identity;
    }

    private LinearLayout pickupOnlyCard(FeedData.Parcel p,boolean compact){
        LinearLayout card=column();card.setPadding(dp(compact?9:12),dp(9),dp(compact?9:12),dp(8));card.setBackground(venueSurface(p));card.setOnClickListener(v->showParcel(p));card.setContentDescription("查看包裹详情");TextView number=text(pickupPhone(p),compact?14:17,INK,true);number.setTag(new PickupPhone(p));number.setContentDescription("取件手机号");card.addView(number);gap(card,5);if(UiLogic.uncertainPickup(p))addUncertainPickupCaption(card,p,compact);else card.addView(pickupCode(p,compact));
        List<String> warnings=new ArrayList<>();if(p.statusConflict)warnings.add("取件状态不一致，请核对");if(p.ownerConflict)warnings.add("收件号码归属需核对");if(p.carrierConflict)warnings.add("承运商信息不一致");if(p.manualOverrideReview)warnings.add("本人确认记录需核对");if(!UiLogic.uncertainPickup(p)&&!p.verificationLabel.isEmpty())warnings.add(p.verificationLabel);if(!warnings.isEmpty()){TextView note=text(String.join(" · ",warnings),13,Color.rgb(137,84,30),true);note.setPadding(0,dp(4),0,0);note.setOnClickListener(v->showSourceDetails(p));card.addView(note);}return card;
    }
    private void addUncertainPickupCaption(LinearLayout parent,FeedData.Parcel p,boolean compact){
        String caption=p.verificationLabel.replace("取走待核实","取走未确认");
        TextView status=text(caption,compact?13:14,Color.rgb(137,84,30),true);status.setTag("uncertain-pickup-status");parent.addView(status);
        Instant event=FeedLogic.transportInstant(p.verificationTime);if(event!=null)parent.addView(text("物流节点  "+DateTimeFormatter.ofPattern("MM-dd HH:mm").withZone(ZoneId.of("Asia/Shanghai")).format(event),13,MUTED,false));
        if(p.retained)parent.addView(text("滞留 · 请核对是否仍待领取",13,RED,true));if(p.querySuspended)parent.addView(text("来源已停用 · 上次物流",13,Color.rgb(137,84,30),true));
        if(p.codeConflict||p.codeReview)parent.addView(text(p.codeConflict?"取件码有冲突，请核对":"取件码需核对",13,Color.rgb(137,84,30),true));
    }
    private LinearLayout pickupCode(FeedData.Parcel p,boolean compact){int ink=p.retained?RED:TEAL;LinearLayout panel=column();panel.setPadding(dp(compact?6:10),dp(5),dp(compact?6:10),dp(5));panel.setMinimumHeight(dp(44));panel.setBackground(shape(p.retained?VisualStyle.RED_FILL:VisualStyle.PICKUP_FILL,p.retained?Color.rgb(226,128,137):VisualStyle.PICKUP_LINE,12));if(p.retained)panel.addView(label("滞留 · 请尽快领取",13,RED,true));if(p.querySuspended)panel.addView(label("来源停用 · 上次取件码",13,Color.rgb(137,84,30),true));TextView code=text(p.code.isEmpty()?(UiLogic.uncertainPickup(p)?"取走状态未确认":"暂无取件码"):p.code,p.code.isEmpty()?16:compact?28:42,ink,true);code.setTypeface(Typeface.MONOSPACE,Typeface.BOLD);code.setMaxLines(1);code.setLetterSpacing(0);if(!p.code.isEmpty())code.setAutoSizeTextTypeUniformWithConfiguration(p.code.length()>12?10:14,compact?30:42,1,android.util.TypedValue.COMPLEX_UNIT_SP);code.setMinHeight(dp(compact?34:48));panel.addView(code,size(-1,-2));addLockerClock(panel,p,false);if(p.codeConflict||p.codeReview&&!p.querySuspended)panel.addView(text(p.codeConflict?"取件码有冲突，请核对":"取件码需核对",13,Color.rgb(137,84,30),true));if(!p.code.isEmpty()){panel.setContentDescription("复制取件码 "+p.code);panel.setOnClickListener(v->copyCode(p.code));}return panel;}
    private String sourceSummary(FeedData.Parcel p){if(p.querySuspended)return p.querySuspendedMessage;List<String> notes=new ArrayList<>();if(data!=null&&UiLogic.trustedPickupWithPartial(p,data.accounts))return UiLogic.verifiedPickupScopeSummary(p,data.accounts);if(p.statusConflict)notes.add("不同来源的取件状态不一致");if(p.ownerConflict)notes.add("收件号码归属需核对");if(p.carrierConflict)notes.add("承运商信息不一致");if(p.manualOverrideReview)notes.add("本人确认记录需与来源核对");if(p.review&&!p.trackingComplete)notes.add(p.conflictsKnown?"运单号不完整，无法完成来源核对":"旧清单未明确运单完整度，请结合来源核对");for(JSONObject source:p.sources){JSONObject a=sourceAccount(source);if(a!=null&&UiLogic.sourceHealth(source,a).issue()){UiLogic.Health h=UiLogic.sourceHealth(source,a);String message=FeedLogic.providerLabel(source.optString("provider",""))+(h.kind.equals("partial")?(source.optString("source_scope").equals("assistant_receive")&&source.optString("source_scope_status").equals("partial")?"："+UiLogic.receiveCoverageLabel(a):"：本轮仅取得部分记录"):"："+h.reason);if(!notes.contains(message))notes.add(message);}else if(!UiLogic.scopedPickupSourceReady(source,a)&&!UiLogic.scopedSourcePaused(source,a)&&!UiLogic.retiredSourcePaused(source,a)&&source.optString("health","").equals("partial")){String message=FeedLogic.providerLabel(source.optString("provider",""))+"：本轮仅取得部分记录";if(!notes.contains(message))notes.add(message);}}return notes.isEmpty()?"来源信息需说明 · 点此查看":String.join("\n",notes);}
    private LinearLayout card(){LinearLayout c=column();c.setPadding(dp(14),dp(13),dp(14),dp(11));c.setBackground(shape(Color.WHITE,LINE,18));return c;}
    private String queryCompletionFooter(){
        FeedData.Refresh task=reportedRefresh!=null?reportedRefresh:data==null?null:data.refresh;if(task==null)return "清单已同步 · 查看详情";
        Instant started=FeedLogic.queryInstant(task.started);List<String> issues=new ArrayList<>();if(data!=null&&started!=null)for(JSONObject account:UiLogic.activeQueryAccounts(data.accounts)){Instant attempt=FeedLogic.queryInstant(account.optString("last_attempt",""));if(attempt==null||attempt.isBefore(started))continue;String kind=FeedLogic.querySummaryKind(UiLogic.loginState(account).kind,UiLogic.health(account).kind);if(kind.matches("ready|syncing|waiting"))continue;String issue=FeedLogic.providerLabel(account.optString("provider",""))+" "+FeedLogic.querySummaryLabel(kind);if(!issues.contains(issue))issues.add(issue);}
        if(!issues.isEmpty())return String.join(" / ",issues.subList(0,Math.min(2,issues.size())))+" · 查看详情";return task.failed>0?task.failed+" 项查询未完成 · 查看详情":"查询完成 · 查看详情";
    }
    private void addCompactProgress(LinearLayout parent){FeedData.Refresh p=reportedRefresh!=null?reportedRefresh:data==null?null:data.refresh;if(!activeQuery()&&(p==null||!p.active())&&actionNotice.isEmpty())return;String label=!activeQuery()&&!actionNotice.isEmpty()?actionNotice:snapshotSyncActive()?"查询已结束 · 清单同步中":p!=null&&p.total>0?"正在查平台  "+p.completed+" / "+p.total:"查询请求处理中…";String changes=refreshChanges.notice();String compact=changes.isEmpty()?label:changes+"\n"+(activeQuery()?"正在查询 · 已返回结果继续同步":queryCompletionFooter());TextView notice=text(compact+"  ›",14,TEAL,true);notice.setMaxLines(changes.isEmpty()?2:4);notice.setEllipsize(android.text.TextUtils.TruncateAt.END);notice.setContentDescription(compact+"，查看查询详情");notice.setPadding(dp(12),dp(8),dp(12),dp(8));notice.setMinHeight(dp(44));notice.setBackground(shape(MINT,0,15));notice.setOnClickListener(v->navigate("mine"));parent.addView(notice);gap(parent,6);}
    private void emptyState(LinearLayout parent,String title,String message){LinearLayout box=column();box.setGravity(Gravity.CENTER);box.setPadding(dp(16),dp(30),dp(16),dp(25));android.widget.ImageView illustration=new android.widget.ImageView(this);illustration.setImageResource(page.equals("logistics")?R.drawable.truck_cute:page.equals("family")?R.drawable.family_cute:R.drawable.package_cute);illustration.setContentDescription("可爱的小包裹插画");box.addView(illustration,size(dp(88),dp(88)));gap(box,17);TextView t=text(title,21,INK,true);t.setGravity(Gravity.CENTER);t.setTypeface(titleTypeface,Typeface.BOLD);box.addView(t);gap(box,10);TextView hint=text(message,16,MUTED,false);hint.setGravity(Gravity.CENTER);box.addView(hint);parent.addView(box);}
    private final class PackageSmile extends View{Paint p=new Paint(3);PackageSmile(Context c){super(c);setContentDescription("微笑的小包裹插画");}protected void onDraw(Canvas c){super.onDraw(c);c.save();c.scale(getWidth()/96f,getHeight()/96f);p.setStyle(Paint.Style.FILL);p.setColor(PEACH);c.drawCircle(48,48,46,p);p.setColor(Color.rgb(255,202,151));c.drawRoundRect(21,27,75,75,10,10,p);p.setColor(TEAL);p.setStyle(Paint.Style.STROKE);p.setStrokeWidth(2.3f);c.drawRoundRect(21,27,75,75,10,10,p);c.drawLine(48,28,48,43,p);c.drawArc(38,48,58,63,20,140,false,p);p.setStyle(Paint.Style.FILL);c.drawCircle(35,48,2,p);c.drawCircle(61,48,2,p);c.restore();}}
    private void addLogisticsFilters(LinearLayout parent){LinearLayout search=row();search.setPadding(dp(16),0,dp(16),dp(7));android.widget.EditText input=new android.widget.EditText(this);input.setSingleLine(true);input.setTextSize(16);input.setTextColor(INK);input.setHintTextColor(MUTED);input.setHint("搜运单、商品、家人");input.setPadding(dp(13),dp(6),dp(13),dp(6));input.setBackground(shape(Color.WHITE,LINE,18));input.setCompoundDrawablesWithIntrinsicBounds(icon("search",MUTED),null,null,null);input.setCompoundDrawablePadding(dp(9));input.setText(searchQuery);input.setContentDescription("搜索物流");search.addView(input,new LinearLayout.LayoutParams(-1,dp(48)));parent.addView(search);input.addTextChangedListener(new android.text.TextWatcher(){public void beforeTextChanged(CharSequence s,int st,int count,int after){}public void onTextChanged(CharSequence s,int st,int before,int count){searchQuery=s.toString();logisticsLimit=40;body.removeAllViews();renderLogistics();parcelScroll.scrollTo(0,0);}public void afterTextChanged(android.text.Editable e){}});
        HorizontalScrollView hs=new HorizontalScrollView(this);hs.setHorizontalScrollBarEnabled(false);LinearLayout tabs=row();tabs.setPadding(dp(16),0,dp(9),dp(5));String[] states={"in_transit","collected","pending","history","other","awaiting","archive","all"},labels={"在途","已取","待取","收件记录","状态待核对","订单待物流","旧记录","全部"};for(int i=0;i<states.length;i++){final String next=states[i];Button b=button(labels[i],state.equals(next),v->{state=next;logisticsLimit=40;resetScroll();render();});LinearLayout.LayoutParams lp=size(-2,dp(44));lp.rightMargin=dp(7);tabs.addView(b,lp);}hs.addView(tabs);parent.addView(hs);
        if(!placeId.isEmpty()||!phoneId.isEmpty()){LinearLayout context=row();context.setPadding(dp(16),0,dp(16),dp(4));TextView caption=text(logisticsFilterCaption()+"  ×",14,TEAL,true);caption.setTag("logistics-context-filter");caption.setMinHeight(dp(40));caption.setGravity(Gravity.CENTER_VERTICAL);caption.setPadding(dp(10),dp(4),dp(10),dp(4));caption.setBackground(shape(MINT,LINE,12));caption.setContentDescription("当前物流筛选："+logisticsFilterCaption()+"，点击清除");caption.setOnClickListener(v->{placeId="";phoneId="";logisticsLimit=40;resetScroll();render();});context.addView(caption,new LinearLayout.LayoutParams(0,-2,1));parent.addView(context);}
    }
    private void openFilteredLogistics(String next){state=next;searchQuery="";logisticsLimit=40;pageScroll.put("logistics",0);navigate("logistics");}
    private String logisticsFilterCaption(){List<String> labels=new ArrayList<>();if(!placeId.isEmpty()){String place="所选门店";if(data!=null)for(FeedData.Parcel p:data.parcels)if(placeId.equals(p.group())){place=p.location();break;}labels.add(place);}if(!phoneId.isEmpty())labels.add(selectedFilterCaption());return String.join(" · ",labels);}
    private void renderLogistics(){
        if(data==null){emptyState(body,"物流小本还空着","连接家里的 NAS 后，完整物流记录会显示在这里。");return;}
        List<FeedData.Parcel> list=new ArrayList<>();for(FeedData.Parcel p:data.parcels)if(UiLogic.logisticsState(p,state)&&UiLogic.matches(p,searchQuery)&&UiLogic.logisticsContext(p,placeId,phoneId))list.add(p);
        Map<String,Instant> completed=new LinkedHashMap<>();if(state.equals("collected")){for(FeedData.Parcel p:list)completed.put(p.id,p.completionInstant());list.sort((a,b)->{Instant first=completed.get(a.id),second=completed.get(b.id);return first==null?second==null?0:1:second==null?-1:second.compareTo(first);});}else list.sort((a,b)->b.updated.compareTo(a.updated));
        if(state.equals("archive")||state.equals("awaiting")){TextView note=text(state.equals("archive")?"来源已停查的上次在途记录；不代表已经取走，全部信息仍可核对。":"仅有下单事实，暂未取得真实运单与运输记录。",14,MUTED,false);note.setPadding(dp(5),dp(5),dp(5),dp(10));body.addView(note);}
        TextView resultCount=text("当前筛选 "+list.size()+" 件",14,MUTED,false);resultCount.setTag("logistics-result-count");resultCount.setPadding(dp(3),0,dp(3),dp(7));body.addView(resultCount);
        if(state.equals("history")){TextView note=text("已投递、代收及旧收件记录保留在这里，不表示当前还要取件。",14,Color.rgb(137,84,30),false);note.setPadding(dp(5),dp(5),dp(5),dp(13));body.addView(note);}
        if(list.isEmpty()){emptyState(body,"这一页暂时没有包裹","试试其他状态，或换一个关键词。");return;}
        Map<String,Integer> totals=new LinkedHashMap<>();if(state.equals("collected"))for(FeedData.Parcel p:list){String day=FeedLogic.completionDay(completed.get(p.id));totals.put(day,totals.getOrDefault(day,0)+1);}
        int shown=0;String previous=null;Instant now=Instant.now();for(FeedData.Parcel p:list){if(shown++>=logisticsLimit)break;
            if(state.equals("collected")){String day=FeedLogic.completionDay(completed.get(p.id));if(!Objects.equals(previous,day)){LinearLayout heading=row();heading.setPadding(dp(3),dp(previous==null?3:10),dp(3),dp(9));TextView date=label(FeedLogic.completionGroup(day,now),18,INK,true);date.setTag("completion-day:"+day);heading.addView(date,new LinearLayout.LayoutParams(0,-2,1));TextView count=text(totals.get(day)+" 件",14,VisualStyle.DEEP_TEAL,true);count.setPadding(dp(8),dp(3),dp(8),dp(3));count.setBackground(shape(VisualStyle.BLUE,0,10));heading.addView(count);body.addView(heading);previous=day;}}
            body.addView(parcelCard(p));gap(body,11);
        }
        if(list.size()>logisticsLimit)body.addView(button("再看一些 · 还有 "+(list.size()-logisticsLimit)+" 件",false,v->{logisticsLimit+=40;render();}));
    }
    private String completionCaption(FeedData.Parcel p,boolean full){Instant instant=p.completionInstant();if(instant==null)return "完成日期待确认";String value=DateTimeFormatter.ofPattern(full?"yyyy-MM-dd HH:mm:ss":"HH:mm:ss").withZone(ZoneId.of("Asia/Shanghai")).format(instant);return (p.manualCollected?"平台完成节点  ":"完成时间  ")+value;}
    private LinearLayout parcelCard(FeedData.Parcel p){LinearLayout c=card();LinearLayout status=row();String label=UiLogic.logisticsDisplay(p).equals("history")?"停查来源 · 上次记录":UiLogic.logisticsDisplay(p).equals("order")?"订单待物流":UiLogic.pickupAction(p).equals("records_only")?"收件记录":UiLogic.pickupAction(p).equals("review")?"状态待核对":p.querySuspended?"上次状态 · "+FeedLogic.statusLabel(p.status,p.manualCollected):p.historical()?"较早待核对":p.absent?"本轮未见 · 待核对":UiLogic.uncertainPickup(p)?"取走状态未确认":FeedLogic.statusLabel(p.status,p.manualCollected);boolean neutral=UiLogic.logisticsDisplay(p).matches("history|order");TextView badge=text(label,14,neutral?MUTED:p.manualCollected?TEAL:p.historical()?Color.rgb(137,84,30):TEAL,true);badge.setPadding(dp(9),dp(5),dp(9),dp(5));badge.setBackground(shape(neutral?BG:p.historical()?PEACH:MINT,0,10));status.addView(badge);c.addView(status);gap(c,9);TextView title=text(p.title(),17,INK,true);c.addView(title);gap(c,7);c.addView(parcelIdentity(p,false));gap(c,10);if(p.status.equals("collected")||p.manualCollected){c.addView(text(completionCaption(p,!state.equals("collected")),14,VisualStyle.DEEP_TEAL,true));gap(c,5);}if(p.manualCollected)c.addView(text("本人确认已取 · 平台轨迹按原文保留",14,TEAL,true));else if(!UiLogic.pickupAction(p).equals("records_only")&&!p.verificationLabel.isEmpty())c.addView(text(p.verificationLabel,14,Color.rgb(137,84,30),true));FeedData.Event latest=p.currentEvent();String last=latest==null?"来源暂未提供物流轨迹":latest.text;TextView event=text(last,16,INK,false);event.setMaxLines(2);event.setEllipsize(android.text.TextUtils.TruncateAt.END);c.addView(event);c.addView(text("物流时间  "+time(latest==null?p.updated:latest.time),14,MUTED,false));gap(c,5);LinearLayout foot=row();TextView tracking=text(p.carrier+" · "+p.tracking,14,MUTED,false);tracking.setMaxLines(1);tracking.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);foot.addView(tracking,new LinearLayout.LayoutParams(0,-2,1));foot.addView(iconButton("chevron-right","查看包裹详情",v->showParcel(p)),size(dp(44),dp(44)));c.addView(foot);c.setOnClickListener(v->showParcel(p));return c;}
    private String compactQueryTime(String raw){String value=time(raw);String today=java.time.LocalDate.now(ZoneId.of("Asia/Shanghai")).toString();return value.startsWith(today)&&value.length()>=16?value.substring(11,16):value.length()>=16?value.substring(5,16):value;}
    private int healthColor(UiLogic.Health h){return h.tone.equals("danger")?RED:h.tone.equals("warning")?Color.rgb(133,87,28):h.tone.equals("success")||h.tone.equals("info")?TEAL:MUTED;}
    private int healthFill(UiLogic.Health h){return h.tone.equals("danger")?Color.rgb(255,239,239):h.tone.equals("warning")?Color.rgb(255,247,232):h.tone.equals("success")||h.tone.equals("info")?MINT:Color.rgb(247,248,245);}
    private int loginColor(UiLogic.LoginState state){return state.tone.equals("danger")?RED:state.tone.equals("warning")?Color.rgb(133,87,28):state.tone.equals("success")?TEAL:MUTED;}
    private int loginFill(UiLogic.LoginState state){return state.tone.equals("danger")?Color.rgb(255,239,239):state.tone.equals("warning")?Color.rgb(255,247,232):state.tone.equals("success")?Color.rgb(246,249,252):Color.rgb(247,248,250);}
    private List<JSONObject> familyAccounts(String phone){List<JSONObject> out=new ArrayList<>();if(data!=null)for(JSONObject a:data.accounts)if(phone.equals(a.optString("phone_id","")))out.add(a);return out;}
    private boolean familyMatches(FeedData.Phone phone){List<JSONObject> accounts=UiLogic.activeQueryAccounts(familyAccounts(phone.id));if(familyFilter.equals("connected")&&!accounts.stream().anyMatch(UiLogic::connected))return false;if(familyFilter.equals("issues")&&!accounts.stream().anyMatch(UiLogic::familyNeedsAttention))return false;return (phone.owner+" "+phone.number).toLowerCase(java.util.Locale.ROOT).contains(familySearch.trim().toLowerCase(java.util.Locale.ROOT));}
    private void addFamilyFilters(LinearLayout parent){
        LinearLayout search=row();search.setPadding(dp(16),0,dp(16),dp(7));android.widget.EditText input=new android.widget.EditText(this);familySearchView=input;input.setSingleLine(true);input.setTextSize(16);input.setTextColor(INK);input.setHintTextColor(MUTED);input.setHint("搜姓名或手机号");input.setPadding(dp(12),dp(4),dp(12),dp(4));input.setBackground(shape(Color.WHITE,LINE,14));input.setCompoundDrawablesWithIntrinsicBounds(icon("search",MUTED),null,null,null);input.setCompoundDrawablePadding(dp(7));input.setText(familySearch);input.setContentDescription("搜索家人");search.addView(input,new LinearLayout.LayoutParams(0,dp(ui().controlHeight),1));LinearLayout.LayoutParams plus=size(dp(44),dp(44));plus.leftMargin=dp(7);search.addView(iconButton("plus","添加家人或管理平台",v->openManagement()),plus);parent.addView(search);
        input.addTextChangedListener(new android.text.TextWatcher(){public void beforeTextChanged(CharSequence s,int start,int count,int after){}public void onTextChanged(CharSequence s,int start,int before,int count){familySearch=s.toString();body.removeAllViews();renderFamily();parcelScroll.scrollTo(0,0);}public void afterTextChanged(android.text.Editable e){}});
        LinearLayout filters=row();filters.setPadding(dp(16),0,dp(16),dp(5));String[] values={"all","connected","issues"},labels={"全部","已登录","需处理"};for(int i=0;i<values.length;i++){final String value=values[i];Button b=button(labels[i],familyFilter.equals(value),v->{familyFilter=value;resetScroll();render();});b.setSingleLine(true);b.setPadding(dp(7),dp(5),dp(7),dp(5));LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,dp(ui().controlHeight),1);if(i>0)lp.leftMargin=dp(7);filters.addView(b,lp);}parent.addView(filters);
    }
    private void renderFamily(){
        if(data==null){emptyState(body,"把全家放在一起","先连接 NAS，再查看家人号码与平台账号。");return;}
        LinearLayout orderTools=row();String current=data.phoneSorting==null?"":data.phoneSorting.mode;
        Button sort=button(PhoneOrderLogic.label(current)+" ▾",false,v->showPhoneSortMenu(v));sort.setContentDescription("家人排序："+PhoneOrderLogic.label(current));sort.setEnabled(!phoneOrderBusy);orderTools.addView(sort,new LinearLayout.LayoutParams(0,-2,1));
        Button arrange=button("手动调整",false,v->showPhoneOrderEditor());arrange.setContentDescription("手动调整家人顺序");arrange.setEnabled(!phoneOrderBusy);LinearLayout.LayoutParams arrangeSize=new LinearLayout.LayoutParams(0,-2,1);arrangeSize.leftMargin=dp(6);arrangeSize.rightMargin=dp(6);orderTools.addView(arrange,arrangeSize);
        orderTools.addView(iconButton("users-round","查看家庭查询账号",v->showAccounts()),size(dp(44),dp(44)));body.addView(orderTools);gap(body,6);Button queryAccounts=button("查询账号 · 启用 "+UiLogic.activeQueryAccounts(data.accounts).size()+" · 已停用 "+UiLogic.pausedQueryAccounts(data.accounts).size(),false,v->showAccounts());queryAccounts.setContentDescription("管理家庭查询账号，只启用账号参与查询");body.addView(queryAccounts);gap(body,8);
        int shown=0;
        for(FeedData.Phone phone:data.phones){if(!familyMatches(phone))continue;shown++;LinearLayout c=column();c.setPadding(dp(12),dp(12),dp(12),dp(9));c.setBackground(shape(VisualStyle.MILK,LINE,16));
            int pending=0,transit=0;for(FeedData.Parcel p:data.parcels)if(p.recipientIds.contains(phone.id)){if(UiLogic.currentPickup(p))pending++;else if(UiLogic.logisticsState(p,"in_transit"))transit++;}
            final String pid = phone.id;
            LinearLayout head = row();
            head.setGravity(Gravity.TOP);
            LinearLayout identity = familyIdentityBlock(phone);
            head.addView(identity, new LinearLayout.LayoutParams(0,-2,1));
            TextView amount = text(pending+" 待取", 14, VisualStyle.DEEP_TEAL, true);
            amount.setTag("family-pickup:"+pid);
            amount.setMinHeight(dp(44));
            amount.setPadding(dp(10),0,dp(10),0);
            amount.setGravity(Gravity.CENTER_VERTICAL);
            amount.setBackground(shape(MINT,VisualStyle.PICKUP_LINE,10));
            amount.setOnClickListener(v->{phoneId=pid;placeId="";placeType="all";pageScroll.put("pickup",0);navigate("pickup");});
            LinearLayout amounts = row();
            amounts.setGravity(Gravity.CENTER_VERTICAL);
            if(ui().stackFamilyIdentity) amounts.addView(amount);
            else {
                LinearLayout.LayoutParams badgeSize = size(-2,-2);
                badgeSize.leftMargin = dp(8);
                head.addView(amount,badgeSize);
            }
            c.addView(head);
            addFamilyNote(c,phone,true);
            if(transit>0){
                TextView onWay=text(transit+" 在途  ›",14,VisualStyle.PHONE_INK,true);
                onWay.setTag("family-transit:"+pid);
                onWay.setMinHeight(dp(44));
                onWay.setPadding(dp(9),0,dp(9),0);
                onWay.setGravity(Gravity.CENTER_VERTICAL);
                onWay.setOnClickListener(v->{phoneId=pid;placeId="";placeType="all";openFilteredLogistics("in_transit");});
                amounts.addView(onWay);
            }
            if(amounts.getChildCount()>0)c.addView(amounts);
            gap(c,8);
            List<String> providers=new ArrayList<>();for(String candidate:new String[]{"cainiao","fengchao","jd","pdd"})if(candidate.equals("fengchao")||!UiLogic.activeQueryAccounts(assigned(phone.id,candidate)).isEmpty())providers.add(candidate);
            int perRow=ui().familyColumns;for(int start=0;start<providers.size();start+=perRow){LinearLayout cells=row();for(int col=0;col<perRow&&start+col<providers.size();col++){final String provider=providers.get(start+col);List<JSONObject> platformAccounts=UiLogic.activeQueryAccounts(assigned(phone.id,provider));UiLogic.LoginSummary summary=new UiLogic.LoginSummary(platformAccounts);UiLogic.LoginState login=summary.attention;LinearLayout cell=column();cell.setPadding(dp(11),dp(7),dp(8),dp(7));cell.setGravity(Gravity.CENTER_VERTICAL);cell.setBackground(shape(loginFill(login),0,12));cell.setMinimumHeight(dp(48));cell.setContentDescription(FeedLogic.providerLabel(provider)+"："+summary.label+(summary.detail.isEmpty()?"":"，"+summary.detail)+"，管理登录");cell.setOnClickListener(v->showFamilyPlatform(phone,provider));cell.setFocusable(true);
                    LinearLayout cellHead=row();TextView platformName=label(FeedLogic.providerLabel(provider),15,INK,true);platformName.setSingleLine(true);cellHead.addView(platformName,new LinearLayout.LayoutParams(0,-2,1));TextView status=text(summary.total>1?summary.total+" 账号":summary.label,13,summary.total>1?MUTED:loginColor(login),true);status.setSingleLine(true);LinearLayout.LayoutParams statusSize=size(-2,-2);statusSize.leftMargin=dp(4);cellHead.addView(status,statusSize);cell.addView(cellHead);if(summary.total>1){cell.addView(text(summary.label,13,loginColor(login),true));if(!summary.detail.isEmpty())cell.addView(text(summary.detail,13,loginColor(login),false));}LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);if(col>0)lp.leftMargin=dp(7);cells.addView(cell,lp);}
                c.addView(cells);if(start+perRow<providers.size())gap(c,6);
            }
            if(!providers.stream().anyMatch(provider->!provider.equals("fengchao"))){TextView shared=text("家人号码用于收件归类，查询账号在上方统一管理。",13,MUTED,false);shared.setPadding(0,dp(6),0,0);c.addView(shared);}
            for(String provider:providers){List<JSONObject> group=UiLogic.activeQueryAccounts(assigned(phone.id,provider));String problem=UiLogic.familyQueryLabel(group);if(problem.isEmpty())continue;gap(c,5);LinearLayout warning=row();warning.setPadding(dp(10),dp(5),dp(9),dp(5));warning.setMinimumHeight(dp(44));warning.setBackground(shape(VisualStyle.RED_FILL,VisualStyle.mix(VisualStyle.RED_FILL,RED,.18f),10));TextView caption=text(FeedLogic.providerLabel(provider)+" · "+problem,14,RED,true);warning.addView(caption,new LinearLayout.LayoutParams(0,-2,1));warning.addView(image("chevron-right",RED),size(dp(18),dp(18)));warning.setContentDescription(FeedLogic.providerLabel(provider)+" · "+problem+"，查看原因与处理");warning.setOnClickListener(v->showFamilyQueryProblems(phone,provider));warning.setFocusable(true);c.addView(warning);}
            body.addView(c);gap(body,9);
        }
        if(shown==0){TextView empty=text("没有符合筛选的家人",16,MUTED,false);empty.setPadding(dp(6),dp(30),dp(6),dp(30));empty.setGravity(Gravity.CENTER);body.addView(empty);}
        int unassigned=0;for(JSONObject a:data.accounts)if(UiLogic.queryAccountEnabled(a)&&a.optString("phone_id","").isEmpty())unassigned++;if(unassigned>0){TextView note=text(unassigned+" 个账号待归属 · 管理账号  ›",14,MUTED,false);note.setMinHeight(dp(44));note.setOnClickListener(v->openManagement());body.addView(note);}
    }
    private void showPhoneSortMenu(View anchor){
        if(phoneOrderBusy)return;android.widget.PopupMenu menu=new android.widget.PopupMenu(this,anchor);
        for(int i=0;i<PhoneOrderLogic.MODES.length;i++){String mode=PhoneOrderLogic.MODES[i];menu.getMenu().add(0,i,i,PhoneOrderLogic.label(mode)).setCheckable(true).setChecked(data!=null&&data.phoneSorting!=null&&data.phoneSorting.mode.equals(mode));}
        menu.setOnMenuItemClickListener(item->{String mode=PhoneOrderLogic.MODES[item.getItemId()];if(data!=null&&data.phoneSorting!=null&&mode.equals(data.phoneSorting.mode))return true;savePhoneSortMode(mode);return true;});menu.show();
    }
    private boolean orderLive(DialogSheet sheet,int sequence,int expected){return !destroyed&&expected==generation&&sequence==phoneOrderSequence&&sheet.active;}
    private String phoneOrderError(Exception failure,boolean attempted,boolean accepted){
        if(failure instanceof FeedTransport.OrderConflict)return "家人号码或排序已被其他设备修改。本次草稿未覆盖 NAS，请重载最新顺序后再调整。";
        if("local_only".equals(failure.getMessage()))return "调整顺序请连接家庭 Wi-Fi。外网继续显示 NAS 已同步顺序，不通过外网保存。";
        if("order_unavailable".equals(failure.getMessage()))return "家里的服务暂不支持排序，请先更新 NAS 服务。";
        if(accepted)return "NAS 已接受排序，但最新清单尚未读回。请更新清单核对，不会自动重复保存。";
        return attempted?"保存结果暂未核实，请重新读取 NAS 顺序再决定是否调整；不会自动重试覆盖。":"暂时连不到家里的 NAS，请连接家庭 Wi-Fi 后再调整。已有顺序继续保留。";
    }
    private void orderFailure(DialogSheet sheet,Exception failure,boolean attempted,boolean accepted){
        sheet.content.removeAllViews();sheet.content.addView(text(phoneOrderError(failure,attempted,accepted),16,INK,false));gap(sheet.content,14);
        sheet.content.addView(button("重新读取 NAS 顺序",false,v->showPhoneOrderEditor()));sheet.content.addView(text("外出可查看同步顺序；调整请连接家庭 Wi-Fi。",14,MUTED,false));
    }
    private void savePhoneSortMode(String mode){
        if(phoneOrderBusy)return;DialogSheet s=sheet("家人排序");s.content.addView(text("正在核对家庭 NAS 的最新顺序…",16,MUTED,false));
        final int expected=generation,sequence=++phoneOrderSequence;final FeedTransport.Config connection=config;phoneOrderBusy=true;
        executor.execute(()->{boolean attempted=false,accepted=false;try{
            if(expected!=generation)throw new Exception("connection_changed");FeedData.PhoneOrder current=transport.phoneOrder(connection);
            if(!orderLive(s,sequence,expected)){handler.post(()->{phoneOrderBusy=false;});return;}
            attempted=true;FeedData.PhoneOrder saved=transport.savePhoneOrder(connection,mode,current.sorting.revision,null);accepted=true;FeedTransport.Result result=readOrderSnapshot(connection,saved,expected);
            handler.post(()->applyPhoneOrderReadback(s,sequence,expected,result,mode));
        }catch(Exception error){final boolean wrote=attempted,confirmed=accepted;handler.post(()->{phoneOrderBusy=false;if(orderLive(s,sequence,expected))orderFailure(s,error,wrote,confirmed);});}});
    }
    private FeedTransport.Result readOrderSnapshot(FeedTransport.Config connection,FeedData.PhoneOrder saved,int expected)throws Exception{
        if(expected!=generation)throw new Exception("connection_changed");FeedTransport.Result result=transport.fetchLocal(connection);
        List<String> ids=new ArrayList<>();for(FeedData.Phone phone:result.data.phones)ids.add(phone.id);
        if(result.data.phoneSorting==null||result.data.phoneSorting.revision<saved.sorting.revision||!PhoneOrderLogic.sameMembers(ids,result.data.phoneSorting.manualIds))throw new Exception("order_snapshot_pending");
        FeedData.PhoneSorting current=result.data.phoneSorting;
        if(current.revision==saved.sorting.revision&&(!current.mode.equals(saved.sorting.mode)||!current.manualIds.equals(saved.sorting.manualIds)))throw new Exception("order_snapshot_pending");
        if(current.mode.equals("manual")&&!ids.equals(current.manualIds))throw new Exception("order_snapshot_pending");
        if(expected!=generation)throw new Exception("connection_changed");storage.write("feed",result.json);storage.write("feed_identity",cacheConnectionIdentity());return result;
    }
    private void applyPhoneOrderReadback(DialogSheet sheet,int sequence,int expected,FeedTransport.Result result,String requestedMode){
        phoneOrderBusy=false;if(destroyed||expected!=generation||sequence!=phoneOrderSequence)return;
        data=result.data;dataReadIdentity=cacheConnectionIdentity();channel=result.channel;clearReadError();cacheWarning="";if(sheet.dialog.isShowing())sheet.dialog.dismiss();render();refreshOpenParcelDetail();
        Toast.makeText(this,data.phoneSorting.mode.equals(requestedMode)?"已与 NAS 同步家人顺序":"已读取 NAS 最新顺序，期间其他设备又有调整",Toast.LENGTH_LONG).show();
    }
    private static final class PhoneOrderDraft {
        final FeedData.PhoneOrder source;List<String> ids;boolean busy;
        PhoneOrderDraft(FeedData.PhoneOrder source){this.source=source;ids=new ArrayList<>();for(FeedData.Phone phone:source.phones)ids.add(phone.id);}
        boolean changed(){return !source.sorting.mode.equals("manual")||!ids.equals(source.sorting.manualIds);}
    }
    private void showPhoneOrderEditor(){
        if(phoneOrderBusy){Toast.makeText(this,"正在读取或保存 NAS 顺序，请稍候",Toast.LENGTH_SHORT).show();return;}
        DialogSheet s=sheet("手动调整家人顺序");s.content.addView(text("正在读取家庭 NAS 的完整家人列表…",16,MUTED,false));final int expected=generation,sequence=++phoneOrderSequence;final FeedTransport.Config connection=config;phoneOrderBusy=true;
        executor.execute(()->{try{FeedData.PhoneOrder current=transport.phoneOrder(connection);handler.post(()->{phoneOrderBusy=false;if(orderLive(s,sequence,expected))renderPhoneOrderEditor(s,new PhoneOrderDraft(current),sequence,expected,connection);});}
            catch(Exception error){handler.post(()->{phoneOrderBusy=false;if(orderLive(s,sequence,expected))orderFailure(s,error,false,false);});}});
    }
    private void renderPhoneOrderEditor(DialogSheet sheet,PhoneOrderDraft draft,int sequence,int expected,FeedTransport.Config connection){
        if(!orderLive(sheet,sequence,expected))return;LinearLayout content=sheet.content;content.removeAllViews();
        content.addView(text("保存后按此手动顺序展示，并与网页同步；当前搜索和筛选不会删减这份完整列表。",14,MUTED,false));gap(content,10);
        for(int index=0;index<draft.ids.size();index++){
            final int position=index;final String id=draft.ids.get(index);FeedData.Phone item=null;for(FeedData.Phone phone:draft.source.phones)if(phone.id.equals(id)){item=phone;break;}if(item==null)continue;
            LinearLayout line=row();line.setPadding(0,dp(4),0,dp(4));LinearLayout words=column();words.addView(text((index+1)+" · "+(item.owner.isEmpty()?"家人":item.owner),15,INK,true));TextView number=text(FeedLogic.displayPhone(item.number,"",reveal),14,MUTED,false);number.setSingleLine(true);number.setAutoSizeTextTypeUniformWithConfiguration(10,14,1,android.util.TypedValue.COMPLEX_UNIT_SP);number.setTag(item);words.addView(number);line.addView(words,new LinearLayout.LayoutParams(0,-2,1));
            View up=iconButton("chevron-right","上移家人 "+item.owner,v->{draft.ids=PhoneOrderLogic.move(draft.ids,id,position-1);renderPhoneOrderEditor(sheet,draft,sequence,expected,connection);});up.setRotation(-90);up.setEnabled(!draft.busy&&index>0);up.setAlpha(up.isEnabled()?1f:.3f);line.addView(up,size(dp(44),dp(44)));
            View down=iconButton("chevron-right","下移家人 "+item.owner,v->{draft.ids=PhoneOrderLogic.move(draft.ids,id,position+1);renderPhoneOrderEditor(sheet,draft,sequence,expected,connection);});down.setRotation(90);down.setEnabled(!draft.busy&&index<draft.ids.size()-1);down.setAlpha(down.isEnabled()?1f:.3f);line.addView(down,size(dp(44),dp(44)));
            Button top=button("置顶",false,v->{draft.ids=PhoneOrderLogic.move(draft.ids,id,0);renderPhoneOrderEditor(sheet,draft,sequence,expected,connection);if(content.getParent() instanceof ScrollView)((ScrollView)content.getParent()).scrollTo(0,0);});top.setTextSize(13);top.setPadding(0,0,0,0);top.setContentDescription("置顶家人 "+item.owner);top.setEnabled(!draft.busy&&index>0);line.addView(top,size(dp(44),dp(44)));content.addView(line);
        }
        gap(content,10);Button save=button(draft.busy?"正在保存 NAS…":"保存到 NAS",true,v->{if(draft.busy||!draft.changed())return;draft.busy=true;phoneOrderBusy=true;renderPhoneOrderEditor(sheet,draft,sequence,expected,connection);final List<String> ids=new ArrayList<>(draft.ids);
            executor.execute(()->{boolean accepted=false;try{if(!orderLive(sheet,sequence,expected))throw new Exception("cancelled");FeedData.PhoneOrder saved=transport.savePhoneOrder(connection,"manual",draft.source.sorting.revision,ids);accepted=true;FeedTransport.Result result=readOrderSnapshot(connection,saved,expected);handler.post(()->applyPhoneOrderReadback(sheet,sequence,expected,result,"manual"));}
                catch(Exception error){final boolean confirmed=accepted;handler.post(()->{phoneOrderBusy=false;draft.busy=false;if(orderLive(sheet,sequence,expected))orderFailure(sheet,error,true,confirmed);});}});
        });save.setEnabled(!draft.busy&&draft.changed()&&!draft.ids.isEmpty());content.addView(save);gap(content,6);content.addView(text("未点保存只改变本次草稿；外网或离线不会写入 NAS。",14,MUTED,false));
    }
    private List<JSONObject> assigned(String pid,String provider){List<JSONObject> out=new ArrayList<>();if(data!=null)for(JSONObject a:data.accounts)if(pid.equals(a.optString("phone_id",""))&&provider.equals(UiLogic.platform(a.optString("provider",""))))out.add(a);return out;}
    private LinearLayout familyIdentityBlock(FeedData.Phone phone) {
        LinearLayout identity = column();
        TextView owner = text(phone.owner.isEmpty() ? "未命名家人" : phone.owner, 19, INK, true);
        owner.setMaxLines(2);
        owner.setEllipsize(android.text.TextUtils.TruncateAt.END);
        identity.addView(owner);
        TextView number = text(FeedLogic.displayPhone(phone.number,"",reveal), 16, VisualStyle.PHONE_INK, false);
        number.setTag(phone);
        number.setFontFeatureSettings("tnum");
        identity.addView(number);
        return identity;
    }

    private void addFamilyNote(LinearLayout parent, FeedData.Phone phone, boolean compact) {
        if(phone.note.isEmpty()) return;
        gap(parent,7);
        LinearLayout note = row();
        note.setGravity(Gravity.TOP);
        note.setPadding(dp(9),dp(6),dp(9),dp(6));
        note.setBackground(shape(VisualStyle.NOTE_FILL,0,8));
        TextView caption = text("备注",13,VisualStyle.NOTE_INK,true);
        note.addView(caption);
        TextView content = text(phone.note,13,MUTED,false);
        LinearLayout.LayoutParams contentSize = new LinearLayout.LayoutParams(0,-2,1);
        contentSize.leftMargin = dp(8);
        note.addView(content,contentSize);
        if(compact && (phone.note.codePointCount(0,phone.note.length())>34 || phone.note.contains("\n"))){
            content.setMaxLines(2);
            content.setEllipsize(android.text.TextUtils.TruncateAt.END);
            note.setMinimumHeight(dp(44));
            TextView action = text("展开",13,VisualStyle.NOTE_INK,true);
            action.setPadding(dp(6),0,0,0);
            note.addView(action);
            note.setOnClickListener(v->{
                boolean expand = content.getMaxLines()==2;
                content.setMaxLines(expand?Integer.MAX_VALUE:2);
                action.setText(expand?"收起":"展开");
            });
        }
        parent.addView(note);
    }

    private void familyIdentity(LinearLayout parent, FeedData.Phone phone) {
        parent.addView(familyIdentityBlock(phone));
        addFamilyNote(parent,phone,false);
    }
    private void accountDetails(LinearLayout parent,JSONObject account){UiLogic.Health h=UiLogic.health(account);LinearLayout box=column();box.setPadding(dp(12),dp(11),dp(12),dp(12));box.setBackground(shape(healthFill(h),0,14));box.addView(text(account.optString("label",FeedLogic.providerLabel(account.optString("provider",""))),17,INK,true));box.addView(label(h.label,16,healthColor(h),true));gap(box,7);box.addView(text(h.reason,16,INK,false));gap(box,7);box.addView(text(h.action,15,MUTED,false));gap(box,8);box.addView(text("最近成功  "+time(account.optString("last_success","")),14,MUTED,false));box.addView(text("最近尝试  "+time(account.optString("last_attempt","")),14,MUTED,false));parent.addView(box);gap(parent,11);}
    private void showFamilyPlatform(FeedData.Phone phone,String provider){DialogSheet s=sheet(FeedLogic.providerLabel(provider)+"登录管理");familyIdentity(s.content,phone);gap(s.content,13);List<JSONObject> accounts=UiLogic.activeQueryAccounts(assigned(phone.id,provider));if(accounts.isEmpty())s.content.addView(text("这个号码没有启用独立查询账号，包裹按平台返回的收件信息归类。",16,MUTED,false));for(JSONObject a:accounts){UiLogic.LoginState login=UiLogic.loginState(a);LinearLayout box=column();box.setPadding(dp(12),dp(11),dp(12),dp(12));box.setBackground(shape(loginFill(login),0,14));box.addView(text(a.optString("label",FeedLogic.providerLabel(provider)),17,INK,true));box.addView(label(login.label,16,loginColor(login),true));s.content.addView(box);gap(s.content,9);}gap(s.content,8);s.content.addView(button(UiLogic.loginAction(new UiLogic.LoginSummary(accounts).attention),false,v->{s.dialog.dismiss();startActivity(new Intent(this,ManagementActivity.class).putExtra("phone_id",phone.id).putExtra("provider",provider));}));s.content.addView(button("查看查询记录",false,v->{s.dialog.dismiss();showQueryRecords(accounts);}));s.content.addView(text("查询是否完整与登录分别记录；仅明确失效或需要验证时重新处理授权。",14,MUTED,false));}
    private void showFamilyQueryProblems(FeedData.Phone phone,String provider){
        DialogSheet sheet=sheet(FeedLogic.providerLabel(provider)+"查询问题");familyIdentity(sheet.content,phone);gap(sheet.content,9);
        for(JSONObject account:assigned(phone.id,provider)){if(!UiLogic.familyQueryFailure(account))continue;accountDetails(sheet.content,account);UiLogic.LoginState login=UiLogic.loginState(account);boolean auth=login.kind.equals("expired")||login.kind.equals("verification");String action=auth?login.kind.equals("verification")?"完成官方验证":"重新登录此账号":localChannel()?"重新查询此账号":config.refreshConfig!=null?"联网刷新全部":"连接家庭 Wi-Fi 后重试";Button retry=button(action,false,v->{
                if(auth){if(!localChannel()){Toast.makeText(this,"官方登录与验证需连接家庭 Wi-Fi。",Toast.LENGTH_LONG).show();return;}sheet.dialog.dismiss();startActivity(attentionManagementIntent(account));return;}
                if(localChannel()){sheet.dialog.dismiss();requestFamilyAccountQuery(account.optString("id",""));return;}
                if(config.refreshConfig!=null)new AlertDialog.Builder(this).setTitle("联网刷新全部").setMessage("NAS 将查询全部已启用账号，无法仅查询当前这一项。提交后仍需等待平台结果，已有清单继续保留。").setNegativeButton("取消",null).setPositiveButton("开始查询",(d,w)->{sheet.dialog.dismiss();remoteFromAttention=true;requestRemoteQuery();}).show();else Toast.makeText(this,"外出可查看查询原因；重试此账号请连接家庭 Wi-Fi。",Toast.LENGTH_LONG).show();
            });retry.setEnabled(!loading&&!activeQuery());sheet.content.addView(retry);gap(sheet.content,10);
        }
    }
    private void showQueryRecords(List<JSONObject> accounts){DialogSheet s=sheet("平台查询记录");if(accounts.isEmpty())s.content.addView(text("这个号码暂无独立账号的查询记录。",16,MUTED,false));for(JSONObject a:accounts)accountDetails(s.content,a);}
    private JSONObject sourceAccount(JSONObject source){if(data!=null)for(JSONObject account:data.accounts)if(!source.optString("account_id","").isEmpty()&&source.optString("account_id").equals(account.optString("id","")))return account;return null;}
    private boolean sourceIssue(FeedData.Parcel p){if(p.querySuspended)return true;if(p.review&&!p.codeReview&&!p.codeConflict)return true;for(JSONObject source:p.sources){JSONObject a=sourceAccount(source);if(a!=null&&UiLogic.sourceHealth(source,a).issue())return true;if(!UiLogic.scopedPickupSourceReady(source,a)&&!UiLogic.scopedSourcePaused(source,a)&&!UiLogic.retiredSourcePaused(source,a)&&source.optString("health","").matches("partial|upstream|network|auth_required|expired|invalid_response|rate_limit"))return true;}return false;}
    private void showSourceDetails(FeedData.Parcel p){DialogSheet s=sheet("包裹来源详情");s.content.addView(text(UiLogic.productTitle(p),17,INK,true));gap(s.content,10);if(!p.code.isEmpty()&&p.conflictsKnown&&p.trackingComplete&&!p.codeReview&&!p.codeConflict&&!p.statusConflict&&!p.ownerConflict&&!p.carrierConflict&&!p.manualOverrideReview&&!p.absent&&!p.historical())s.content.addView(text("当前取件信息未报告冲突；来源查询完整度与取件码分别判断。",16,TEAL,false));else s.content.addView(text("来源完整度与取件码分别记录，请结合来源时间核对。",16,MUTED,false));gap(s.content,11);for(JSONObject source:p.sources){JSONObject a=sourceAccount(source);if(a!=null)accountDetails(s.content,a);else{String state=source.optString("health",source.optString("status","unknown"));JSONObject record=new JSONObject();try{record.put("label",source.optString("label","来源")).put("status",state).put("last_success",source.optString("seen_at",""));}catch(Exception ignored){}accountDetails(s.content,record);}}if(p.sources.isEmpty())s.content.addView(text("旧清单未提供逐来源状态，已有物流与取件信息保留。",16,MUTED,false));}

    private void openManagement(){startActivity(new Intent(this,ManagementActivity.class));}
    private void renderMine(){
        LinearLayout intro=card();LinearLayout line=row();line.addView(image("package",TEAL),size(dp(42),dp(42)));LinearLayout names=column();TextView title=text("全家取件",22,INK,true);title.setTypeface(titleTypeface,Typeface.BOLD);names.addView(title);String version="";try{version=getPackageManager().getPackageInfo(getPackageName(),0).versionName;}catch(Exception ignored){}names.addView(text("轻轻打开，一起取走  ·  "+version,14,MUTED,false));LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);lp.leftMargin=dp(12);line.addView(names,lp);intro.addView(line);body.addView(intro);gap(body,14);renderAttentionSummary(body);
        LinearLayout actions=card();actionRow(actions,"link","家庭连接",config.configured()?"已保存 · 内外网自动选路":"尚未连接",v->showSettings());actionRow(actions,"download","App 更新",downloadingUpdate?"正在下载并校验…":checkingUpdate?"正在检查新版本…":availableRelease==null?"检查新版本":"新版本 "+availableRelease.versionName,v->{if(availableRelease!=null)offerUpdate();else checkUpdate(true);});actionRow(actions,"users-round","管理家人与平台","连接家庭 Wi-Fi 后管理",v->openManagement());actionRow(actions,reveal?"eye":"eye-off","手机号显隐",reveal?"当前显示完整号码":"当前隐藏中间号码",v->toggleNumbers());body.addView(actions);gap(body,17);
        body.addView(label("同步小记录",20,INK,true));gap(body,10);addRefreshProgress(body);addQueryTimes(body);LinearLayout snapshot=card();snapshot.addView(label("NAS 清单",17,INK,true));snapshot.addView(text(data==null?"尚未取得清单":"清单生成  "+time(data.generatedAt),14,MUTED,false));snapshot.addView(text(channel,14,MUTED,false));if(!lastError.isEmpty())snapshot.addView(text(lastError,16,RED,false));if(!cacheWarning.isEmpty())snapshot.addView(text(cacheWarning,14,Color.rgb(137,84,30),false));snapshot.addView(text("清单生成时间与平台查询时间分别记录。查询失败时，保留已有包裹。",14,MUTED,false));body.addView(snapshot);gap(body,12);TextView license=text("素材与开源许可  ›",14,MUTED,false);license.setMinHeight(dp(48));license.setGravity(Gravity.CENTER_VERTICAL);license.setOnClickListener(v->showLicenses());body.addView(license);
    }
    private JSONObject attentionAccount(FeedData.AttentionItem item){if(data!=null)for(JSONObject account:data.accounts)if(item.accountId.equals(account.optString("id","")))return account;return null;}
    private String attentionWho(FeedData.AttentionItem item){JSONObject account=attentionAccount(item);if(account==null)return "平台账号";String who=account.optString("label","");String phoneId=account.optString("phone_id","");if(data!=null)for(FeedData.Phone phone:data.phones)if(phone.id.equals(phoneId)){who=(phone.owner.isEmpty()?"家人":phone.owner)+" · "+FeedLogic.displayPhone(phone.number,"",reveal);break;}return FeedLogic.providerLabel(account.optString("provider",""))+" · "+who;}
    private String attentionImpact(FeedData.AttentionItem item){String known="已关联 "+item.pending+" 件当前待取、"+item.inTransit+" 件在途";if(item.covered>0)known+="；其中 "+item.covered+" 件待取另有正常来源同码";if(item.impact.equals("pickup"))return known+"。可能影响取件，请核对；不代表这些包裹已确认查询失败。";if(item.impact.equals("coverage"))return known+"。查询覆盖需核对，仍可能漏掉新包裹。";return known+"。本项为信息提醒，未据此认定当前取件受阻。";}
    private void renderAttentionSummary(LinearLayout parent){
        if(data==null)return;List<FeedData.AttentionItem> items=UiLogic.attentionItems(data);LinearLayout box=card();box.setTag("attention-summary");int pickup=UiLogic.pickupAttentionCount(data),coverage=0;for(FeedData.AttentionItem item:items)if(item.impact.equals("coverage"))coverage++;
        box.addView(label("取件与查询提醒",18,INK,true));if(items.isEmpty()){box.addView(text(data.attention==null?"旧清单未提供完整提醒；已检查明确的登录或验证问题。":"当前没有新的账号处理提醒；平台实际时间仍可在查询记录核对。",14,MUTED,false));}
        else{box.addView(text("可能影响取件 "+pickup+" 项 · 覆盖需核对 "+coverage+" 项",14,pickup>0?RED:MUTED,true));FeedData.AttentionItem first=items.get(0);gap(box,6);TextView firstWho=text(attentionWho(first),14,INK,true);firstWho.setTag(first);box.addView(firstWho);box.addView(text(first.title,16,first.tone.equals("danger")?RED:INK,true));box.addView(text(first.reason,14,MUTED,false));gap(box,5);Button open=button("查看与处理 "+items.size()+" 项提醒",false,v->showAttention());open.setTag("attention-open");box.addView(open);}
        parent.addView(box);gap(parent,12);
    }
    private void showAttention(){
        DialogSheet sheet=sheet("取件与查询提醒");if(data==null){sheet.content.addView(text("连接后查看账号提醒，已有清单继续保留。",16,MUTED,false));return;}List<FeedData.AttentionItem> items=UiLogic.attentionItems(data);if(items.isEmpty()){sheet.content.addView(text("当前没有明确的待处理提醒；这不代表已取得所有平台全部包裹。",16,MUTED,false));return;}
        for(FeedData.AttentionItem item:items){LinearLayout box=column();box.setTag("attention-item:"+item.accountId);box.setPadding(dp(12),dp(11),dp(12),dp(10));box.setBackground(shape(item.tone.equals("danger")?VisualStyle.RED_FILL:item.tone.equals("warning")?PEACH:MINT,LINE,14));TextView who=text(attentionWho(item),15,INK,true);who.setTag(item);box.addView(who);box.addView(label(item.title,17,item.tone.equals("danger")?RED:INK,true));gap(box,5);box.addView(text(item.reason,15,INK,false));gap(box,5);box.addView(text(attentionImpact(item),14,MUTED,false));box.addView(text("尝试 "+compactQueryTime(item.lastAttempt)+" · 成功 "+compactQueryTime(item.lastSuccess),14,MUTED,false));gap(box,7);String action=attentionAction(item);Button handle=button(action,false,v->handleAttention(item,sheet));handle.setTag("attention-action:"+item.accountId);handle.setEnabled(!loading&&!activeQuery());box.addView(handle);sheet.content.addView(box);gap(sheet.content,10);}
    }
    private String attentionAction(FeedData.AttentionItem item){if(item.action.equals("login"))return "处理此账号登录";if(item.action.equals("verify"))return "完成此账号验证";if(item.action.equals("retry"))return localChannel()?"重新查询此账号":config.refreshConfig!=null?"联网刷新全部":"查看查询原因";return "查看查询原因";}
    private Intent attentionManagementIntent(JSONObject account){Intent manage=new Intent(this,ManagementActivity.class);String phone=account.optString("phone_id",""),provider=UiLogic.platform(account.optString("provider",""));if(!phone.isEmpty()&&provider.matches("cainiao|fengchao|jd|pdd"))manage.putExtra("phone_id",phone).putExtra("provider",provider);return manage;}
    private void handleAttention(FeedData.AttentionItem item,DialogSheet sheet){
        JSONObject account=attentionAccount(item);if(account==null){Toast.makeText(this,"此账号已变更，请先更新清单后核对。",Toast.LENGTH_LONG).show();return;}
        if(item.action.equals("login")||item.action.equals("verify")){String phone=account.optString("phone_id",""),provider=UiLogic.platform(account.optString("provider",""));if(!localChannel()){Toast.makeText(this,"登录与官方验证需连接家庭 Wi-Fi；当前授权和包裹继续保留。",Toast.LENGTH_LONG).show();return;}sheet.dialog.dismiss();startActivity(attentionManagementIntent(account));return;}
        if(item.action.equals("retry")&&localChannel()){sheet.dialog.dismiss();requestAttentionQuery(item);return;}
        if(item.action.equals("retry")&&config.refreshConfig!=null){new AlertDialog.Builder(this).setTitle("联网刷新全部").setMessage("此操作会让 NAS 查询全部已启用账号，无法仅查询当前这一项。提交后仍需等待平台结果，已有清单继续显示。").setNegativeButton("取消",null).setPositiveButton("开始查询",(d,w)->{sheet.dialog.dismiss();remoteFromAttention=true;requestRemoteQuery();}).show();return;}
        sheet.dialog.dismiss();showQueryRecords(java.util.Collections.singletonList(account));
    }
    private void requestAttentionQuery(FeedData.AttentionItem item){requestFamilyAccountQuery(item.accountId);}
    private void requestFamilyAccountQuery(String accountId){
        if(loading||activeQuery()||destroyed)return;refreshChanges.clear();loading=true;requestingQuery=true;actionNotice="正在核对家中连接并提交该账号查询，尚未代表查询完成。";handler.removeCallbacks(periodicRefresh);render();final int expected=generation;final FeedTransport.Config connection;try{connection=new FeedTransport.Config(config.json());}catch(Exception invalid){loading=false;requestingQuery=false;return;}
        executor.execute(()->{try{if(destroyed||generation!=expected||!connection.localUrl.equals(config.localUrl)||!connection.sameReadConnection(config))throw new Exception("cancelled");FeedTransport.Result current=transport.fetchLocal(connection);boolean exists=false;for(JSONObject account:current.data.accounts)if(accountId.equals(account.optString("id","")))exists=true;if(!exists)throw new Exception("account_changed");if(destroyed||generation!=expected||!connection.localUrl.equals(config.localUrl)||!connection.sameReadConnection(config))throw new Exception("cancelled");JSONObject reply=transport.requestAccountQuery(connection,accountId);String state=reply.optString("status");String notice=state.equals("cooldown")?"该账号刚已请求查询，请稍后再试；未重复发起。":state.equals("coalesced")?"此账号已有查询，本次已合并；请等待平台结果。":state.equals("queued")?"该账号已排队；尚未完成查询。":"该账号查询已受理；尚未完成查询。";handler.post(()->{if(destroyed||generation!=expected)return;loading=false;requestingQuery=false;actionNotice=notice;Toast.makeText(this,notice,Toast.LENGTH_LONG).show();pullSnapshot();});}
            catch(Exception error){handler.post(()->{if(destroyed||generation!=expected)return;loading=false;requestingQuery=false;String kind=error.getMessage();actionNotice="needs_verification".equals(kind)?"此账号需要重新授权或官方验证，请更新清单后处理；未重复查询。":"account_changed".equals(kind)?"该账号已变更，请更新清单后核对；未提交查询。":"local_only".equals(kind)?"定向查询需要家庭 Wi-Fi；已有包裹保留。":"本次提交结果未确认，未自动重发；请更新清单核对，已有包裹保留。";Toast.makeText(this,actionNotice,Toast.LENGTH_LONG).show();render();scheduleRefresh();});}});
    }
    private void actionRow(LinearLayout p,String icon,String title,String subtitle,View.OnClickListener click){LinearLayout r=row();r.setPadding(0,dp(10),0,dp(10));r.addView(image(icon,TEAL),size(dp(25),dp(25)));LinearLayout words=column();words.addView(label(title,17,INK,true));words.addView(text(subtitle,14,MUTED,false));LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);lp.leftMargin=dp(12);r.addView(words,lp);r.addView(image("chevron-right",MUTED),size(dp(20),dp(20)));r.setOnClickListener(click);r.setFocusable(true);p.addView(r);}
    private void showLicenses(){DialogSheet s=sheet("素材与开源许可");s.content.addView(text("界面图标：Lucide（ISC / MIT）。小插画：Microsoft Fluent Emoji（MIT）。包裹伙伴：本项目原创生成插画（OpenAI ImageGen，2026-10-24），随产品界面分发。圆体标题：Family Parcel Rounded UI，基于 ChillRound 子集并改名（SIL OFL 1.1）。动态内容使用系统字体，取件码使用系统粗体数字。",16,INK,false));for(int resource:new int[]{R.raw.lucide_license,R.raw.fluent_emoji_license,R.raw.font_license,R.raw.parcel_pal_notice})try(InputStream in=getResources().openRawResource(resource)){gap(s.content,14);s.content.addView(text(FeedTransport.readBody(in,24000),14,MUTED,false));}catch(Exception ignored){}}

    private void addRefreshProgress(LinearLayout parent){
        FeedData.Refresh progress=!remoteRequestId.isEmpty()?reportedRefresh:reportedRefresh!=null?reportedRefresh:data==null?null:data.refresh;
        if(actionNotice.isEmpty()&&(progress==null||!progress.active()))return;
        LinearLayout box=column();box.setPadding(dp(13),dp(11),dp(13),dp(12));
        boolean trouble=progress!=null&&(progress.state.equals("failed")||progress.failed>0||progress.skipped>0);
        int ink=trouble?Color.rgb(133,89,17):TEAL;box.setBackground(shape(trouble?Color.rgb(255,246,224):Color.rgb(232,246,239),0,13));
        if(progress!=null){
            String caption=progress.state.equals("queued")?"查询已排队":progress.state.equals("running")?"正在向平台查询":progress.state.equals("completed")?"最近一轮查询已结束":progress.state.equals("failed")?"本轮查询未完成":"查询状态";
            if(progress.total>0)caption+="  "+progress.completed+" / "+progress.total;
            box.addView(text(caption,16,ink,true));
            if(!progress.message.isEmpty())box.addView(text(progress.message,14,ink,false));
            if(progress.terminal())box.addView(text("成功 "+progress.succeeded+" · 失败 "+progress.failed+" · 跳过 "+progress.skipped+"  "+time(progress.completedAt),14,ink,false));
        }
        if(!actionNotice.isEmpty())box.addView(text(actionNotice,14,ink,false));if(!refreshChanges.notice().isEmpty()){TextView changes=text(refreshChanges.notice(),14,VisualStyle.DEEP_TEAL,true);changes.setTag("refresh-change-summary");box.addView(changes);}
        parent.addView(box);gap(parent,9);
    }
    private void addQueryTimes(LinearLayout parent){
        if(data==null||data.accounts.isEmpty())return;
        LinearLayout panel=column();panel.setPadding(dp(12),dp(10),dp(12),dp(10));panel.setBackground(shape(Color.WHITE,LINE,13));panel.addView(label("平台实际查询时间  ›",14,INK,true));gap(panel,4);
        Map<String,List<JSONObject>> providers=new LinkedHashMap<>();for(String provider:new String[]{"fengchao","cainiao","jd","pdd"})providers.put(provider,new ArrayList<>());
        for(JSONObject account:UiLogic.activeQueryAccounts(data.accounts)){String provider=UiLogic.platform(account.optString("provider",""));if(!provider.isEmpty())providers.computeIfAbsent(provider,key->new ArrayList<>()).add(account);}
        for(Map.Entry<String,List<JSONObject>> group:providers.entrySet()){
            if(group.getValue().isEmpty())continue;FeedLogic.QuerySummary summary=new FeedLogic.QuerySummary();
            for(JSONObject account:group.getValue())summary.add(UiLogic.queryAccountEnabled(account),account.optString("last_success",""),UiLogic.loginState(account).kind,UiLogic.health(account).kind);
            String line=FeedLogic.providerLabel(group.getKey())+"  "+summary.caption();Integer seconds=data.queryIntervals.get(group.getKey());if(seconds!=null)line+="  (计划约 "+(seconds>=3600&&seconds%3600==0?seconds/3600+" 小时":Math.max(1,seconds/60)+" 分钟")+")";panel.addView(text(line,14,summary.failed?Color.rgb(133,89,17):MUTED,false));
        }
        panel.addView(text("仅统计启用账号 · 已暂停账号不参与时间与异常统计",13,MUTED,false));panel.setOnClickListener(v->showAccounts());parent.addView(panel);gap(parent,10);
    }
    private void addPickupVerification(LinearLayout parent,FeedData.Parcel parcel,boolean detail){
        if(UiLogic.pickupAction(parcel).matches("review|records_only")){if(detail){gap(parent,9);parent.addView(text(UiLogic.pickupActionLabel(parcel),15,MUTED,true));if(!UiLogic.pickupActionReason(parcel).isEmpty())parent.addView(text(UiLogic.pickupActionReason(parcel),14,MUTED,false));}return;}
        if(parcel.verificationLabel.isEmpty())return;gap(parent,9);
        LinearLayout notice=column();notice.setPadding(dp(12),dp(9),dp(12),dp(10));notice.setBackground(shape(Color.rgb(255,247,229),Color.rgb(239,216,169),12));
        int ink=Color.rgb(133,89,17);notice.addView(text(parcel.verificationLabel,15,ink,true));
        if(detail&&!parcel.verificationMessage.isEmpty())notice.addView(text(parcel.verificationMessage,14,ink,false));
        if(!parcel.verificationTime.isEmpty())notice.addView(text("对应物流节点  "+time(parcel.verificationTime),14,ink,false));
        parent.addView(notice);
    }
    private LinearLayout codePanel(FeedData.Parcel parcel, boolean withCopy) {
        int fill = parcel.retained ? VisualStyle.RED_FILL : VisualStyle.MILK, border = parcel.retained ? Color.rgb(234,150,156) : Color.rgb(183,218,201), ink = parcel.retained ? RED : TEAL;
        LinearLayout panel = column(); panel.setPadding(dp(14),dp(9),dp(14),dp(12)); panel.setBackground(shape(fill,border,19));
        LinearLayout top = row();TextView status=label(UiLogic.pickupAction(parcel).equals("records_only")?"历史取件码":UiLogic.pickupAction(parcel).equals("review")?"上次取件码 · 当前状态待核对":parcel.retained?"丰巢滞留中 · 请尽快领取":parcel.querySuspended?"来源停用 · 上次取件码":!parcel.verificationLabel.isEmpty()?"取件码 · 取走待核实":"取件码 · 等待本人领取",14,ink,true);top.addView(status,new LinearLayout.LayoutParams(0,-2,1));
        if(withCopy&&!parcel.code.isEmpty()&&!parcel.historical()){top.addView(iconButton("copy","复制取件码 "+parcel.code,v->copyCode(parcel.code)),size(dp(44),dp(44)));}
        panel.addView(top); gap(panel,3);
        TextView code = text(parcel.code.isEmpty()?"暂无取件码":parcel.code,parcel.code.isEmpty()?24:42,ink,true);
        code.setTypeface(Typeface.MONOSPACE,Typeface.BOLD); code.setLetterSpacing(.025f); code.setMaxLines(1);if(!parcel.code.isEmpty())code.setAutoSizeTextTypeUniformWithConfiguration(parcel.code.length()>12?10:14,42,1,android.util.TypedValue.COMPLEX_UNIT_SP);else code.setTextSize(22);code.setMinHeight(dp(56));code.setIncludeFontPadding(true);panel.addView(code,size(-1,-2));
        if(parcel.querySuspended&&!UiLogic.pickupAction(parcel).equals("records_only"))panel.addView(text(parcel.querySuspendedMessage,14,Color.rgb(133,89,17),false));
        if (parcel.codeConflict||!parcel.querySuspended&&(parcel.codeReview||parcel.historical())) panel.addView(text(parcel.historical()?"较早记录 · 是否仍可取请核对":parcel.codeConflict?"取件码有冲突，请核对":"取件码需核对",14,Color.rgb(133,89,17),true));
        addLockerClock(panel,parcel,true);
        return panel;
    }
    private void copyCode(String code) {
        ((ClipboardManager)getSystemService(CLIPBOARD_SERVICE)).setPrimaryClip(ClipData.newPlainText("取件码",code));if(root!=null)InteractionFeedback.success(root); Toast.makeText(this,"取件码已复制",Toast.LENGTH_SHORT).show();
    }
    private DialogSheet sheet(String title) {
        if (openedDialog != null) openedDialog.dismiss();
        Dialog dialog = new Dialog(this); dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout shell = column(); shell.setPadding(dp(16),dp(12),dp(16),dp(10)); shell.setBackground(shape(Color.WHITE,0,22));
        LinearLayout top = row(); top.addView(label(title,21,INK,true),new LinearLayout.LayoutParams(0,-2,1));
        EyeButton eyes = eye(); eyes.setOnClickListener(v -> { reveal = !reveal; getPreferences(MODE_PRIVATE).edit().putBoolean("reveal_numbers",reveal).apply(); render(); updatePhoneLabels(shell); eyes.setContentDescription(reveal?"隐藏完整手机号":"显示完整手机号"); eyes.invalidate(); }); top.addView(eyes,size(dp(46),dp(46)));
        Button close = button("×",false,v -> dialog.dismiss()); close.setTextSize(26); close.setContentDescription("关闭" + title); LinearLayout.LayoutParams closeSize = size(dp(48),dp(48)); closeSize.leftMargin = dp(8); top.addView(close,closeSize);
        shell.addView(top); gap(shell,12); View separator = new View(this); separator.setBackgroundColor(LINE); shell.addView(separator,size(-1,dp(1)));
        ScrollView scroll = new ScrollView(this); LinearLayout content = column(); content.setPadding(0,dp(16),0,dp(20)); scroll.addView(content); shell.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        dialog.setContentView(shell); dialog.show(); Window window = dialog.getWindow(); window.setBackgroundDrawableResource(android.R.color.transparent);
        UiLogic.LayoutPolicy layout=ui();window.setLayout(dp(layout.dialogWidth),dp(layout.dialogHeight));window.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE); window.setDimAmount(.38f);
        shell.getViewTreeObserver().addOnGlobalLayoutListener(()->{if(dialog.isShowing())InteractionFeedback.applyTree(shell);});InteractionFeedback.applyTree(shell);
        openedDialog = dialog; return new DialogSheet(dialog,content);
    }
    private final class DialogSheet { final Dialog dialog; final LinearLayout content;volatile boolean active=true; DialogSheet(Dialog d,LinearLayout c){dialog=d;content=c;d.setOnDismissListener(ignored->{active=false;if(activeParcelSheet==this){activeParcelSheet=null;activeParcelId="";activeParcelRevision="";}handler.post(MainActivity.this::maybeOfferAutomaticUpdate);});} }
    private android.widget.EditText manualPickupField(LinearLayout panel, String caption, String example, int max) {
        TextView title = text(caption, 15, INK, true);
        android.widget.EditText value = new android.widget.EditText(this);
        int id = View.generateViewId();
        value.setId(id);
        title.setLabelFor(id);
        value.setSingleLine(true);
        value.setTextSize(16);
        value.setHint(example);
        value.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(max)});
        panel.addView(title);
        panel.addView(value);
        gap(panel, 10);
        return value;
    }

    private void showManualPickup() {
        DialogSheet sheet = sheet("添加取件码");
        sheet.content.addView(text("从快递平台复制取件码，在家庭 Wi-Fi 下保存到全家清单。", 15, MUTED, false));
        gap(sheet.content, 12);
        android.widget.EditText code = manualPickupField(sheet.content, "取件码", "例如 1-2-3456", 40);
        android.widget.EditText location = manualPickupField(sheet.content, "取件地点", "例如 妈妈驿站", 120);
        android.widget.EditText title = manualPickupField(sheet.content, "物品名称（选填）", "", 100);
        List<String> ids = new ArrayList<>();
        List<String> people = new ArrayList<>();
        ids.add("");
        people.add("暂不指定");
        if (data != null) for (FeedData.Phone phone : data.phones) {
            ids.add(phone.id);
            people.add(phone.owner);
        }
        Spinner recipient = new Spinner(this);
        recipient.setId(View.generateViewId());
        TextView recipientLabel = text("收件人", 15, INK, true);
        recipientLabel.setLabelFor(recipient.getId());
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, people);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        recipient.setAdapter(adapter);
        recipient.setMinimumHeight(dp(48));
        sheet.content.addView(recipientLabel);
        sheet.content.addView(recipient);
        TextView message = text("", 14, RED, false);
        message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        sheet.content.addView(message);
        sheet.content.addView(button("保存到待取清单", true, tapped -> {
            String pickupCode = code.getText().toString().trim();
            String place = location.getText().toString().trim();
            if (pickupCode.isEmpty()) { code.setError("请填写取件码"); return; }
            if (place.isEmpty()) { location.setError("请填写取件地点"); return; }
            FeedTransport.Config connection = config;
            if (connection.localUrl.isEmpty()) { message.setText("请先连接家庭 NAS。"); return; }

            JSONObject pickup = new JSONObject();
            try {
                pickup.put("code", pickupCode).put("location", place)
                    .put("title", title.getText().toString().trim())
                    .put("phone_id", ids.get(Math.max(0, recipient.getSelectedItemPosition())));
            } catch (org.json.JSONException invalid) {
                message.setText("请检查填写的取件信息。");
                return;
            }
            Button save = (Button) tapped;
            int expected = generation;
            save.setEnabled(false);
            save.setText("正在保存…");
            message.setText("");
            executor.execute(() -> {
                try {
                    if (expected != generation || destroyed) return;
                    boolean created = transport.addManualPickup(connection, pickup);
                    handler.post(() -> {
                        if (destroyed || expected != generation) return;
                        if (sheet.active) {
                            sheet.dialog.dismiss();
                            placeId = "";
                            phoneId = "";
                            resetScroll();
                        }
                        Toast.makeText(this, created ? "已添加到待取清单" : "清单里已有这条取件信息", Toast.LENGTH_SHORT).show();
                        pullSnapshot();
                    });
                } catch (Exception error) {
                    handler.post(() -> {
                        if (!sheet.active || destroyed) return;
                        String reason = error.getMessage();
                        message.setText("invalid_pickup".equals(reason) ? "请核对取件码、地点和收件人。" :
                            "当前未能保存。请连接家庭 Wi-Fi 后重试。");
                        save.setEnabled(true);
                        save.setText("保存到待取清单");
                    });
                }
            });
        }));
    }

    private void showParcel(FeedData.Parcel parcel) {
        DialogSheet sheet=sheet("包裹详情");activeParcelSheet=sheet;activeParcelId=parcel.id;activeParcelRevision=parcel.detailRevision;renderParcelDetail(sheet,parcel);
    }
    private FeedData.Parcel currentParcel(String id){if(data!=null)for(FeedData.Parcel p:data.parcels)if(p.id.equals(id))return p;return null;}
    private void refreshOpenParcelDetail(){
        DialogSheet sheet=activeParcelSheet;if(sheet==null||!sheet.active||openedDialog!=sheet.dialog||!sheet.dialog.isShowing())return;
        FeedData.Parcel parcel=currentParcel(activeParcelId);String revision=parcel==null?"missing":parcel.detailRevision;if(revision.equals(activeParcelRevision))return;
        View parent=(View)sheet.content.getParent();final ScrollView scroll=parent instanceof ScrollView?(ScrollView)parent:null;final int oldY=scroll==null?0:scroll.getScrollY();activeParcelRevision=revision;sheet.content.removeAllViews();
        if(parcel==null){sheet.content.addView(text("当前清单暂未找到这条记录",18,INK,true));gap(sheet.content,12);sheet.content.addView(text("未据此认定包裹已签收或已取走。请从最新清单核对；当前窗口保留，方便返回。",16,MUTED,false));collectedButton=null;}
        else renderParcelDetail(sheet,parcel);
        InteractionFeedback.applyTree(sheet.content);if(scroll!=null)scroll.post(()->{if(sheet.active&&activeParcelSheet==sheet)scroll.scrollTo(0,oldY);});
    }
    private List<PickupSourceGroups.Group> pickupSourceGroups(FeedData.Parcel parcel){
        List<PickupSourceGroups.Entry> entries=new ArrayList<>();
        for(JSONObject source:parcel.codeSources){String label=source.optString("label","");if(label.isEmpty())label=FeedLogic.providerLabel(source.optString("provider",""));
            entries.add(new PickupSourceGroups.Entry(source.optString("pickup_code",""),label,source.optString("account_id",""),source.optString("location",""),source.optString("event_at",""),source.optString("seen_at",""),source.optString("status",""),Boolean.TRUE.equals(source.opt("eligible")),source.optString("health",""),Boolean.TRUE.equals(source.opt("fallback_eligible")),source.opt("absent") instanceof Boolean,Boolean.TRUE.equals(source.opt("absent")),Boolean.TRUE.equals(source.opt("query_suspended")),source.optString("source_id","")));}
        return PickupSourceGroups.withinParcel(entries);
    }
    private void addPickupSourceGroups(LinearLayout host,FeedData.Parcel parcel){
        List<PickupSourceGroups.Group> groups=pickupSourceGroups(parcel);if(groups.isEmpty())return;int sourceRows=0;for(PickupSourceGroups.Group group:groups)sourceRows+=group.sources.size();
        LinearLayout records=column();records.setTag("pickup-source-groups");records.setVisibility(View.GONE);
        Button fold=button("取件码来源核对 · "+groups.size()+" 组码 · "+sourceRows+" 条来源  ▾",false,v->{records.setVisibility(records.getVisibility()==View.VISIBLE?View.GONE:View.VISIBLE);});fold.setTag("pickup-source-groups-toggle");host.addView(fold);host.addView(records);
        for(PickupSourceGroups.Group group:groups){LinearLayout box=column();box.setPadding(dp(10),dp(9),dp(10),dp(10));box.setBackground(shape(VisualStyle.MILK,LINE,12));TextView code=text(group.code,28,TEAL,true);code.setTypeface(Typeface.MONOSPACE,Typeface.BOLD);code.setMaxLines(1);code.setAutoSizeTextTypeUniformWithConfiguration(14,28,1,android.util.TypedValue.COMPLEX_UNIT_SP);box.addView(code);
            box.addView(text(group.sources.size()+" 条来源 · 相同码仅展示一次，地点与时间按原文保留",13,MUTED,false));
            for(PickupSourceGroups.Entry source:group.sources){gap(box,8);box.addView(text(source.label+" · "+PickupSourceGroups.evidenceCaption(source),14,INK,true));if(!source.location.isEmpty())box.addView(text(source.location,14,INK,false));box.addView(text("物流 "+time(source.eventAt)+" · 查询 "+time(source.seenAt),13,MUTED,false));box.addView(text("来源查询 "+PickupSourceGroups.healthCaption(source.health)+(source.status.isEmpty()?"":" · 物流 "+FeedLogic.statusLabel(source.status,false)),13,MUTED,false));}
            records.addView(box);gap(records,7);
        }gap(host,8);
    }
    private void renderParcelDetail(DialogSheet sheet,FeedData.Parcel parcel){
        LinearLayout content=sheet.content;
        content.addView(text(parcel.title(),21,INK,true)); gap(content,8); content.addView(parcelIdentity(parcel,false)); gap(content,8);
        content.addView(text(parcel.carrier + "  " + parcel.tracking,14,MUTED,false)); gap(content,16);
        if(parcel.statusConflict&&!parcel.statusConflictMessage.isEmpty()){content.addView(text(parcel.statusConflictMessage,15,RED,true));gap(content,10);}
        if ("pending".equals(parcel.status)){if(UiLogic.currentPickup(parcel)||!parcel.code.isEmpty())content.addView(codePanel(parcel,true));}
        else {content.addView(text(FeedLogic.statusLabel(parcel.status,parcel.manualCollected),22,"exception".equals(parcel.status)?RED:TEAL,true));if(parcel.manualCollected)content.addView(text("本人已确认取走；平台返回的物流轨迹按原文保留。",15,MUTED,false));}
        if(parcel.status.equals("collected")&&!parcel.manualCollected&&parcel.completionBasis.equals("native_pickup")&&parcel.completionInstant()==null)content.addView(text("平台明确已取，未返回取走时间",15,MUTED,false));
        if(parcel.status.equals("collected")||parcel.manualCollected){gap(content,8);content.addView(text(completionCaption(parcel,true),15,VisualStyle.DEEP_TEAL,true));}
        addPickupVerification(content,parcel,true);
        gap(content,16); content.addView(text(parcel.location(),18,INK,true)); gap(content,5);
        if(!parcel.statusText.isEmpty())content.addView(text("来源查询状态  "+parcel.statusText,14,MUTED,false));
        FeedData.Event current=parcel.collectionSummary();if(current!=null){gap(content,9);content.addView(label("当前物流",17,INK,true));content.addView(text(current.text,16,INK,false));content.addView(text("物流时间  "+time(current.time),14,MUTED,false));}
        content.addView(text("物流更新  " + time(parcel.updated),14,MUTED,false)); content.addView(text("来源账号查询  " + time(parcel.seen),14,MUTED,false));
        if(parcel.manualCollected||!parcel.status.equals("collected")){
            gap(content,12);Button ledger=button(markingCollected?"正在保存并核实…":parcel.manualCollected?"撤销本人已取确认":"本人确认已取",false,v->confirmCollected(parcel));ledger.setTag(Boolean.valueOf(parcel.manualCollected));collectedButton=ledger;ledger.setEnabled(!markingCollected);content.addView(ledger);
            content.addView(text("仅家庭 Wi-Fi 可保存到 NAS；本人确认与平台物流分别记录。",14,MUTED,false));
        }
        addPickupSourceGroups(content,parcel);
        for(String source:parcel.sourceQueries){int split=source.lastIndexOf("  ");if(split>0)content.addView(text(source.substring(0,split)+"  账号查询于 "+time(source.substring(split+2)),14,MUTED,false));}
        if(sourceIssue(parcel)){TextView explanation=text(sourceSummary(parcel),14,Color.rgb(137,84,30),false);explanation.setPadding(0,dp(9),0,dp(7));explanation.setOnClickListener(v->showSourceDetails(parcel));content.addView(explanation);}
        gap(content,22); content.addView(label("运输、到站与取件记录",19,INK,true));
        content.addView(text(parcel.events.size() + " 条记录 · 来源与原始时间分别保留",14,MUTED,false)); gap(content,13);
        if (parcel.events.isEmpty()) content.addView(text("来源暂未提供此前轨迹，已有取件信息继续保留。",16,MUTED,false));
        for (int i=0;i<parcel.events.size();i++) {
            FeedData.Event event=parcel.events.get(i); LinearLayout line=row(); line.setGravity(Gravity.TOP);
            TextView dot=text("●",15,i==0?TEAL:Color.rgb(169,194,182),true); line.addView(dot,size(dp(22),-2));
            LinearLayout node=column(); node.addView(text(time(event.time),15,i==0?INK:MUTED,true)); gap(node,4);
            if (!event.stage.isEmpty()) { node.addView(text(event.stage,15,TEAL,true)); gap(node,3); }
            if(event.stateScope.equals("unmatched_lifecycle")){node.addView(text("其他入柜批次 · 不参与当前取件状态",14,MUTED,true));gap(node,3);}
            node.addView(text(event.text,16,INK,false)); if(!event.sources.isEmpty()){gap(node,5);node.addView(text(String.join(" · ",event.sources),14,MUTED,false));}
            gap(node,20); line.addView(node,new LinearLayout.LayoutParams(0,-2,1)); content.addView(line);
        }
        if (!parcel.sourceLabels.isEmpty()) { gap(content,8); content.addView(label("查询来源",17,INK,true)); content.addView(text(String.join("\n",parcel.sourceLabels),15,MUTED,false)); }
    }
    private void updatePhoneLabels(View view){
        if(view.getTag() instanceof QueryAccountTag)view.setContentDescription(queryAccountDescription(((QueryAccountTag)view.getTag()).account));
        if(view instanceof TextView&&view.getTag() instanceof FeedData.AttentionItem)((TextView)view).setText(attentionWho((FeedData.AttentionItem)view.getTag()));
        if(view instanceof TextView&&view.getTag() instanceof PickupPhone)((TextView)view).setText(pickupPhone(((PickupPhone)view.getTag()).parcel));
        if(view instanceof TextView&&view.getTag() instanceof FeedData.Phone)((TextView)view).setText(FeedLogic.displayPhone(((FeedData.Phone)view.getTag()).number,"",reveal));
        if(view instanceof ViewGroup){ViewGroup group=(ViewGroup)view;for(int i=0;i<group.getChildCount();i++)updatePhoneLabels(group.getChildAt(i));}
    }
    private void confirmCollected(FeedData.Parcel parcel){
        if(markingCollected)return;
        if(!localChannel()||!lastError.isEmpty()){Toast.makeText(this,"请连接家庭 Wi-Fi 并更新清单后再确认；外网和离线不会写入",Toast.LENGTH_LONG).show();return;}
        final boolean collected=!parcel.manualCollected;
        new AlertDialog.Builder(this).setTitle(collected?"确认已经取走？":"撤销本人确认？")
            .setMessage(UiLogic.productTitle(parcel)+"\n\n"+(collected?"仅记录本人已取，不修改平台原始物流。":"恢复按平台物流判断；不会通知平台改状态。"))
            .setNegativeButton("再看看",null).setPositiveButton(collected?"确认已取":"撤销确认",(dialog,which)->{FeedData.Parcel current=currentParcel(parcel.id);if(current==null){Toast.makeText(this,"清单已变化，请先核对最新记录",Toast.LENGTH_LONG).show();return;}if(collected&&current.status.equals("collected")&&!current.manualCollected){Toast.makeText(this,"平台已更新为已取／已签收，无需再手工确认",Toast.LENGTH_LONG).show();return;}saveCollected(current.id,collected);}).show();
    }
    private void saveCollected(String id,boolean collected){
        if(markingCollected)return;markingCollected=true;if(collectedButton!=null){collectedButton.setText("正在保存并核实…");collectedButton.setEnabled(false);}Toast.makeText(this,"正在保存本人确认，尚未核实结果",Toast.LENGTH_SHORT).show();final int expected=generation;final FeedTransport.Config connection=config;
        executor.execute(()->{try{if(expected!=generation)throw new Exception("connection_changed");transport.setCollected(connection,id,collected);handler.post(()->{markingCollected=false;if(destroyed||expected!=generation)return;if(openedDialog!=null)openedDialog.dismiss();Toast.makeText(this,"NAS 已保存本人确认，正在更新清单",Toast.LENGTH_LONG).show();pullSnapshot();});}
            catch(Exception error){final String reason=error.getMessage();handler.post(()->{markingCollected=false;if(destroyed)return;if(collectedButton!=null){collectedButton.setText(Boolean.TRUE.equals(collectedButton.getTag())?"撤销本人已取确认":"本人确认已取");collectedButton.setEnabled(true);}Toast.makeText(this,"local_only".equals(reason)?"当前网络不能保存确认，请连接家庭 Wi-Fi":"not_found".equals(reason)?"包裹已变化，请更新清单后核对":"确认结果未能核实，已有清单保留；请先更新清单再决定是否重试",Toast.LENGTH_LONG).show();});}});
    }
    private void showSettings() {
        DialogSheet sheet=sheet("连接与设置"); LinearLayout content=sheet.content;
        content.addView(text(config.configured()?"已保存家庭连接":"尚未连接",21,INK,true)); gap(content,8);
        content.addView(text("内网入口  "+ReadFeedback.safeAddress(config.localUrl)+"\n外网入口  "+ReadFeedback.safeAddress(config.remoteUrl),14,MUTED,false));
        content.addView(text(data==null?"尚未取得清单":"当前清单  "+time(data.generatedAt)+" · "+channel,14,MUTED,false));
        content.addView(text(config.refreshConfig==null?"外网主动查询连接暂未就绪；仍可更新已导出的清单。":"已保存外网主动查询连接；提交后按 NAS 回执显示进度。",14,MUTED,false));
        if(!lastError.isEmpty())content.addView(text(lastError,15,RED,false));if(!cacheWarning.isEmpty())content.addView(text(cacheWarning,14,Color.rgb(137,84,30),false));
        content.addView(button("更新 NAS 清单",false,v->{sheet.dialog.dismiss();pullSnapshot();}));gap(content,10);
        content.addView(text("平台账号留在飞牛 NAS。手机通过 NAS 查询包裹，不需要再逐个平台登录。",16,MUTED,false)); gap(content,18);
        content.addView(button("在家 Wi-Fi 一键配对",true,v->{sheet.dialog.dismiss();pair();})); gap(content,10);
        content.addView(button("导入连接文件",false,v->{sheet.dialog.dismiss();importConnection();})); gap(content,10);
        content.addView(button("查看平台查询状态",false,v->{sheet.dialog.dismiss();showAccounts();})); gap(content,20);
        content.addView(button("家人与平台账号",false,v->{sheet.dialog.dismiss();startActivity(new Intent(this,ManagementActivity.class));})); gap(content,10);
        content.addView(text("添加号码、平台登录：连接家庭 Wi-Fi 后管理",14,MUTED,false));gap(content,18);
        content.addView(button(availableRelease==null?"检查 App 更新":"发现新版本 "+availableRelease.versionName,availableRelease!=null,v->{sheet.dialog.dismiss();if(availableRelease!=null)offerUpdate();else checkUpdate(true);}));gap(content,20);
        content.addView(label("使用方式",17,INK,true)); gap(content,7);
        content.addView(text("• 打开自动更新 NAS 清单，平台实际查询时间单独显示。\n• 内外网点“向平台查询”会明确发起查询并显示 NAS 回执与进度。\n• 外网使用独立查询权限，不必重新登录平台；没有查询连接时仍可更新清单。\n• 点眼睛切换完整手机号。\n• 丰巢滞留在取件码框内红色提醒。\n• 断网或平台查询失败，继续保留上次包裹。",15,MUTED,false)); gap(content,20);
        String version="";try{version=getPackageManager().getPackageInfo(getPackageName(),0).versionName;}catch(Exception ignored){}
        content.addView(text("全家取件 "+version,14,MUTED,false));
    }
    private FeedData.Phone familyPhone(JSONObject account){if(data!=null)for(FeedData.Phone phone:data.phones)if(phone.id.equals(account.optString("phone_id","")))return phone;return null;}
    private void storedManagement(JSONObject account,boolean history){if(!localChannel()){Toast.makeText(this,history?"已停用账号的历史保存在 NAS，请连接家庭 Wi-Fi 查看。":"恢复查询或管理登录，请连接家庭 Wi-Fi。",Toast.LENGTH_LONG).show();return;}String id=account.optString("id","");if(!id.matches("[A-Za-z0-9_-]{1,100}"))return;if(openedDialog!=null)openedDialog.dismiss();startActivity(new Intent(this,ManagementActivity.class).putExtra("account_id",id).putExtra("account_history",history));}
    private void showStoredAccount(JSONObject account){DialogSheet s=sheet(FeedLogic.providerLabel(account.optString("provider",""))+" · 已停用");FeedData.Phone phone=familyPhone(account);s.content.addView(text(phone==null?account.optString("label","平台账号"):phone.owner,16,INK,true));if(phone!=null){TextView number=text(FeedLogic.displayPhone(phone.number,"",reveal),16,INK,false);number.setTag(phone);s.content.addView(number);}gap(s.content,7);s.content.addView(text("保存的登录状态："+UiLogic.loginState(account).label,15,MUTED,false));s.content.addView(text("不参与自动查询，原授权与历史记录保留。",14,MUTED,false));gap(s.content,10);s.content.addView(button("查看历史记录",false,v->storedManagement(account,true)));s.content.addView(button("恢复 / 管理此账号",false,v->storedManagement(account,false)));gap(s.content,8);s.content.addView(text("恢复后将增加自动查询账号。",13,MUTED,false));}
    private static final class QueryAccountTag{final JSONObject account;QueryAccountTag(JSONObject account){this.account=account;}}
    private String queryAccountDescription(JSONObject account){FeedData.Phone phone=familyPhone(account);return FeedLogic.providerLabel(account.optString("provider",""))+"，"+(phone==null?account.optString("label","平台账号"):phone.owner+"，"+FeedLogic.displayPhone(phone.number,"",reveal))+"，"+(UiLogic.queryAccountEnabled(account)?UiLogic.loginState(account).label:"已停用")+"，管理账号";}
    private void queryAccountRow(LinearLayout host,JSONObject account){boolean active=UiLogic.queryAccountEnabled(account);LinearLayout line=row();line.setMinimumHeight(dp(52));line.setPadding(dp(9),dp(7),dp(9),dp(7));line.setBackground(shape(active?VisualStyle.MINT:VisualStyle.MILK,LINE,11));LinearLayout who=column();FeedData.Phone phone=familyPhone(account);who.addView(text(FeedLogic.providerLabel(account.optString("provider",""))+" · "+(phone==null?account.optString("label","平台账号"):phone.owner),15,INK,true));if(phone!=null){TextView number=text(FeedLogic.displayPhone(phone.number,"",reveal),14,MUTED,false);number.setTag(phone);who.addView(number);}line.addView(who,new LinearLayout.LayoutParams(0,-2,1));line.addView(text(active?UiLogic.loginState(account).label:"已停用",13,active?loginColor(UiLogic.loginState(account)):MUTED,true));LinearLayout.LayoutParams arrow=size(dp(18),dp(18));arrow.leftMargin=dp(6);line.addView(image("chevron-right",MUTED),arrow);line.setTag(new QueryAccountTag(account));line.setContentDescription(queryAccountDescription(account));line.setOnClickListener(v->{if(!active){showStoredAccount(account);return;}FeedData.Phone owner=familyPhone(account);if(owner!=null)showFamilyPlatform(owner,UiLogic.platform(account.optString("provider","")));else showQueryRecords(java.util.Collections.singletonList(account));});line.setFocusable(true);host.addView(line);gap(host,6);}
    private void showAccounts(){DialogSheet s=sheet("家庭查询账号");if(data==null){s.content.addView(text("连接后显示各平台查询账号",16,MUTED,false));return;}List<JSONObject> active=UiLogic.activeQueryAccounts(data.accounts),paused=UiLogic.pausedQueryAccounts(data.accounts);s.content.addView(text("启用 "+active.size()+" · 停用 "+paused.size(),16,TEAL,true));gap(s.content,6);s.content.addView(text("仅启用账号参与查询，家人号码仍用于归类包裹。",14,MUTED,false));gap(s.content,6);TextView scope=text(UiLogic.queryCoverageText(data.accounts)+"\n登录状态只表示该账号授权状态，不表示已覆盖家人的全部包裹。",14,MUTED,false);scope.setVisibility(View.GONE);Button coverage=button("覆盖范围与查询来源  ▾",false,v->scope.setVisibility(scope.getVisibility()==View.VISIBLE?View.GONE:View.VISIBLE));s.content.addView(coverage);s.content.addView(scope);gap(s.content,10);for(JSONObject account:active)queryAccountRow(s.content,account);if(!paused.isEmpty()){LinearLayout archived=column();archived.setVisibility(View.GONE);Button fold=button("已停用账号 · "+paused.size()+"  ▾",false,v->{boolean open=archived.getVisibility()!=View.VISIBLE;if(open&&archived.getChildCount()==0)for(JSONObject account:paused)queryAccountRow(archived,account);archived.setVisibility(open?View.VISIBLE:View.GONE);});fold.setContentDescription("展开或收起 "+paused.size()+" 个已停用账号，原授权与历史保留");s.content.addView(fold);s.content.addView(archived);}}

    private boolean onWifi(){
        ConnectivityManager connectivity=(ConnectivityManager)getSystemService(CONNECTIVITY_SERVICE);
        NetworkCapabilities network=connectivity.getNetworkCapabilities(connectivity.getActiveNetwork());
        return network!=null&&network.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
    }
    private void pair(){
        if(loading)return;
        if(!onWifi()){setReadError("setup_wifi");render();return;}
        pendingManualQuery=false;loading=true;clearReadError();render();final int expected=++generation;
        executor.execute(()->{
            try{FeedTransport.Config paired=transport.bootstrap(BOOTSTRAP).retainRefreshFrom(config);storage.write("connection",paired.json().toString());
                handler.post(()->{if(destroyed||generation!=expected)return;if(!paired.sameReadConnection(config)){clearRemote();clearSnapshotSync();}config=paired;loading=false;enableUpdateReminders();Toast.makeText(this,"家庭连接已保存",Toast.LENGTH_SHORT).show();pullSnapshot();autoCheckUpdate(true);});
            }catch(Exception error){handler.post(()->{if(destroyed||generation!=expected)return;loading=false;setReadError(FeedTransport.errorCode(error));render();});}
        });
    }
    private void onRefreshButton(){
        if(loading||activeQuery())return;
        beginRefreshChanges();
        if(!localQueryChannel(channel)){
            if(config.refreshConfig!=null){remoteFromAttention=false;requestRemoteQuery();return;}
            pendingManualQuery=config.configured();pendingManualGeneration=generation;pendingManualBinding=manualQueryBinding();capabilityCheckedAt=0;reportedRefresh=null;actionNotice="正在检查联网查询连接，随后发起本次查询…";pullSnapshot();return;
        }
        requestPlatformQuery();
    }
    private void beginRefreshChanges(){if(data!=null&&cacheConnectionIdentity().equals(dataReadIdentity))refreshChanges.begin(generation,manualQueryBinding(),data.generatedAt,UiLogic.changeEntries(data));else refreshChanges.clear();}
    private void bindRefreshChanges(FeedData.Refresh task,String acceptance){if(task!=null)refreshChanges.bind(task.id,"coalesced".equals(acceptance));}
    private void observeRefreshChanges(){if(data==null||data.refresh==null)return;refreshChanges.observe(generation,manualQueryBinding(),data.refresh.id,data.refresh.state,data.generatedAt,UiLogic.changeEntries(data));}
    private boolean localQueryChannel(String readChannel){boolean cellular=false,wifi=false,ethernet=false;try{ConnectivityManager manager=(ConnectivityManager)getSystemService(CONNECTIVITY_SERVICE);NetworkCapabilities caps=manager.getNetworkCapabilities(manager.getActiveNetwork());if(caps!=null){cellular=caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR);wifi=caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);ethernet=caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET);}}catch(Exception unknownNetwork){}return FeedLogic.preferLocalQuery("家中直连".equals(readChannel),cellular,wifi,ethernet);}
    private String manualQueryBinding(){return manualQueryBinding(config);}
    private String manualQueryBinding(FeedTransport.Config connection){try{return AppUpdater.hex(java.security.MessageDigest.getInstance("SHA-256").digest((connection.localUrl+"\n"+connection.localKey+"\n"+connection.remoteUrl+"\n"+connection.remoteKey+"\n"+connection.remoteKind+"\n"+connection.remotePassword+"\n"+connection.remoteFilename+"\n"+connection.remoteInitUrl).getBytes(java.nio.charset.StandardCharsets.UTF_8)));}catch(Exception unavailable){return "";}}
    private boolean continueManualQuery(FeedTransport.Config discovered,String readChannel){if(!pendingManualQuery)return false;FeedTransport.Config connection=discovered==null?config:discovered;String route=FeedLogic.manualQueryRoute(pendingManualGeneration,generation,pendingManualBinding,manualQueryBinding(connection),localQueryChannel(readChannel),connection.refreshConfig!=null);pendingManualQuery=false;if(discovered!=null)config=discovered;switch(route){case "local":requestPlatformQuery();return true;case "remote":remoteFromAttention=false;requestRemoteQuery();return true;case "cancel":refreshChanges.clear();actionNotice="家庭连接已变化，本次查询已取消；请确认连接后重新点击联网查询。";break;default:refreshChanges.clear();actionNotice="仅更新了 NAS 清单；联网查询连接尚未就绪，本次没有查询平台。请在家中 Wi-Fi 打开一次以补齐连接。";}return false;}
    private String connectionBinding()throws Exception{return AppUpdater.hex(java.security.MessageDigest.getInstance("SHA-256").digest((config.remoteUrl+"\n"+config.remoteInitUrl+"\n"+config.remotePassword).getBytes(java.nio.charset.StandardCharsets.UTF_8)));}
    private String readConnectionBinding()throws Exception{return AppUpdater.hex(java.security.MessageDigest.getInstance("SHA-256").digest((config.localUrl+"\n"+config.localKey+"\n"+config.remoteUrl+"\n"+config.remoteInitUrl+"\n"+config.remotePassword).getBytes(java.nio.charset.StandardCharsets.UTF_8)));}
    private String completionNotice(FeedData.Refresh task){String stamp=task.completedAt.isEmpty()?"":" "+shortTime(task.completedAt);return task.state.equals("failed")?"联网查询"+stamp+"未完成，已有包裹继续保留。":"联网查询"+stamp+"已结束：成功 "+task.succeeded+"，失败 "+task.failed+"，跳过 "+task.skipped+"。";}
    private String snapshotNotice(){if(awaitingSnapshot==null)return "";return snapshotSyncActive()?(awaitingSnapshot.state.equals("failed")?"查询未完整执行，正在同步已取得的清单；已有包裹继续保留。":"查询已结束，清单同步中；已有包裹继续显示，尚未确认本轮最新清单。"):(completionNotice(awaitingSnapshot)+"暂未确认对应的最新清单，已有记录保留；可稍后更新清单，不会自动重新查询平台。");}
    private void clearSnapshotSync(){awaitingSnapshot=null;snapshotDeadline=0;snapshotReadAttempts=0;try{storage.write("snapshot_pending","{}");}catch(Exception ignored){}}
    private void beginSnapshotSync(FeedData.Refresh terminal){
        if(terminal==null||!terminal.terminal()||terminal.id.isEmpty())return;
        if(awaitingSnapshot==null||!awaitingSnapshot.id.equals(terminal.id)){snapshotDeadline=System.currentTimeMillis()+60000;snapshotReadAttempts=0;}
        awaitingSnapshot=terminal;reportedRefresh=terminal;actionNotice=snapshotNotice();
        try{JSONObject task=new JSONObject().put("id",terminal.id).put("state",terminal.state).put("started_at",terminal.started).put("updated_at",terminal.updated).put("completed_at",terminal.completedAt).put("total",terminal.total).put("completed",terminal.completed).put("succeeded",terminal.succeeded).put("failed",terminal.failed).put("skipped",terminal.skipped).put("message",terminal.message);storage.write("snapshot_pending",new JSONObject().put("refresh",task).put("deadline",snapshotDeadline).put("binding",readConnectionBinding()).toString());}catch(Exception ignored){}
    }
    private void reconcileSnapshotSync(){
        if(awaitingSnapshot==null)return;FeedData.Refresh terminal=awaitingSnapshot;reportedRefresh=terminal;snapshotReadAttempts++;
        if(data!=null&&data.refresh!=null&&FeedLogic.snapshotConfirms(terminal.id,data.refresh.id,data.refresh.state)){clearSnapshotSync();reportedRefresh=terminal;actionNotice=completionNotice(terminal)+" 最新清单已同步。";}
        else actionNotice=snapshotNotice();
    }
    private void savePending()throws Exception{storage.write("remote_pending",new JSONObject().put("request_id",remoteRequestId).put("deadline",remoteDeadline).put("binding",connectionBinding()).toString());}
    private void clearRemote(){remoteRequestId="";remoteDeadline=0;try{storage.write("remote_pending","{}");}catch(Exception ignored){}}
    private void requestRemoteQuery(){
        if(config.refreshConfig==null||loading||destroyed)return;
        if(!refreshChanges.active())beginRefreshChanges();
        pendingManualQuery=false;clearSnapshotSync();
        activeRefreshId="";loading=true;requestingQuery=true;clearReadError();reportedRefresh=null;actionNotice="正在发送查询请求，已有包裹继续显示。";handler.removeCallbacks(periodicRefresh);render();final int expected=generation;
        executor.execute(()->{
            boolean prepared=false;
            try{
                try{RemoteRefresh.Config current=transport.fetchRefreshConfig(config);config.refreshConfig=current;storage.write("connection",config.json().toString());capabilityCheckedAt=System.currentTimeMillis();}catch(Exception unavailableCapability){if(config.refreshConfig==null)throw unavailableCapability;}
                String device=getPreferences(MODE_PRIVATE).getString("refresh_device_id","");if(!device.matches("[0-9a-f]{32}")){device=java.util.UUID.randomUUID().toString().replace("-","");getPreferences(MODE_PRIVATE).edit().putString("refresh_device_id",device).commit();}
                RefreshCommand command=new RefreshCommand(java.util.UUID.randomUUID().toString().replace("-",""),device,System.currentTimeMillis()/1000,config.refreshConfig.keyId,config.refreshConfig.key);
                remoteRequestId=command.id;progressSnapshotAttempt=0;progressSnapshotCompleted=-1;remoteDeadline=System.currentTimeMillis()+REMOTE_TRACK_MS;savePending();prepared=true;
                remoteUploader.deliver(config.refreshConfig,command);
                handler.post(()->{if(destroyed||generation!=expected)return;loading=false;requestingQuery=false;actionNotice=remoteFromAttention?"请求已送达，等待 NAS 接收；范围为全部已启用账号，尚未完成。":"请求已送达，等待 NAS 接收；尚未代表平台查询完成。";render();pollRemoteRefresh();});
            }catch(Exception error){final boolean mayHaveSent=prepared;handler.post(()->{if(destroyed||generation!=expected)return;loading=false;requestingQuery=false;if(mayHaveSent){actionNotice="发送结果暂未确认，正在核对 NAS 回执；不会自动重发。";render();pollRemoteRefresh();}else{refreshChanges.clear();clearRemote();actionNotice="本次查询请求未能发送，已有清单继续保留。";render();scheduleRefresh();}});}
        });
    }
    private void pollRemoteRefresh(){
        if(loading||destroyed)return;handler.removeCallbacks(periodicRefresh);
        if(!remoteActive()){refreshChanges.clear();clearRemote();actionNotice="暂未确认查询已结束，NAS 可能仍在后台继续；先更新已取得的清单。";pullSnapshot();return;}
        loading=true;final int expected=generation;final String requested=remoteRequestId;
        executor.execute(()->{
            try{RemoteRefresh.Status status=transport.fetchRefreshStatus(config,requested);
                FeedTransport.Result progressResult=null;final String readIdentity=cacheConnectionIdentity();
                long now=android.os.SystemClock.elapsedRealtime();int completed=status.refresh==null?0:status.refresh.completed;
                if(!status.terminal()&&FeedLogic.progressSnapshotDue(now,progressSnapshotAttempt,completed,progressSnapshotCompleted)){
                    progressSnapshotAttempt=now;progressSnapshotCompleted=completed;try{progressResult=transport.fetch(config);}catch(Exception snapshotUnavailable){}
                }
                final FeedTransport.Result partial=progressResult;
                handler.post(()->{if(destroyed||generation!=expected||!requested.equals(remoteRequestId))return;loading=false;
                    if(partial!=null&&!regressiveSnapshot(partial.data,readIdentity)){data=partial.data;dataReadIdentity=readIdentity;channel=partial.channel;clearReadError();cacheWarning="";cacheAcceptedSnapshot(partial,expected,readIdentity);}
                    reportedRefresh=status.refresh;if(status.status.matches("started|queued|coalesced"))bindRefreshChanges(status.refresh,status.status);observeRefreshChanges();actionNotice=status.notice()+(remoteFromAttention?"（查询范围：全部已启用账号）":"");
                    if(status.terminal()){if(!status.status.matches("started|queued|coalesced"))refreshChanges.clear();if(status.status.matches("started|queued|coalesced")&&status.refresh!=null&&status.refresh.terminal())beginSnapshotSync(status.refresh);clearRemote();pullSnapshot();}else{render();refreshOpenParcelDetail();scheduleRefresh();}});
            }catch(Exception error){handler.post(()->{if(destroyed||generation!=expected)return;loading=false;actionNotice="暂未取得 NAS 回执，正在稍后核对；不会自动重发查询。";render();scheduleRefresh();});}
        });
    }
    private void requestPlatformQuery(){
        if(loading||destroyed)return;if(!refreshChanges.active())beginRefreshChanges();pendingManualQuery=false;clearSnapshotSync();clearRemote();loading=true;requestingQuery=true;reportedRefresh=null;clearReadError();actionNotice="正在请求 NAS 向平台查询…";render();handler.removeCallbacks(periodicRefresh);final int expected=generation;
        executor.execute(()->{
            try{FeedTransport.RefreshResponse response=transport.requestPlatformRefresh(config);
                handler.post(()->{if(destroyed||generation!=expected)return;loading=false;requestingQuery=false;reportedRefresh=response.refresh;
                    if(response.status.equals("cooldown")){refreshChanges.clear();activeRefreshId="";actionNotice="此次未发起新查询：刚刚已查询，请 "+response.retryAfter+" 秒后再试；已有清单继续保留。";}
                    else{bindRefreshChanges(response.refresh,response.status);activeRefreshId=response.refresh.id;activeRefreshDeadline=android.os.SystemClock.elapsedRealtime()+180000;actionNotice=response.status.equals("queued")?"已排队，等待正在进行的查询结束。":response.status.equals("coalesced")?"已合并到正在进行的查询，无需重复提交。":"NAS 已受理，正在向平台查询；完成前保留已有包裹。";}
                    pullSnapshot();});
            }catch(Exception error){String code=error.getMessage();handler.post(()->{if(destroyed||generation!=expected)return;loading=false;requestingQuery=false;refreshChanges.clear();activeRefreshId="";reportedRefresh=null;actionNotice="local_only".equals(code)?"主动查询仅限家庭网络；外网可更新 NAS 已导出的清单。":"refresh_unavailable".equals(code)?"NAS 服务暂未提供主动查询，已有清单继续保留。":"本次查询请求未能确认受理，已保留已有包裹。";pullSnapshot();});}
        });
    }
    private void pullSnapshot(){
        if(loading||destroyed)return;
        if(!remoteRequestId.isEmpty()){pollRemoteRefresh();return;}
        handler.removeCallbacks(periodicRefresh);
        if(!config.configured()){if(onWifi())pair();else {setReadError("unconfigured");render();}return;}
        loading=true;clearReadError();if(freshness!=null){freshness.setText(freshnessText());refreshButton.setText(refreshButtonLabel());updateRefreshFeedback();}
        final int expected=generation;final String readIdentity=cacheConnectionIdentity();final FeedTransport.Config connection=config;
        executor.execute(()->{
            try{FeedTransport.Result result=transport.fetch(connection);
                FeedTransport.Config refreshedConfig=null;
                if("家中直连".equals(result.channel))try{
                    String bootstrap=new java.net.URI(connection.localUrl).resolve("/api/mobile-bootstrap").toString();
                    FeedTransport.Config fresh=transport.bootstrap(bootstrap).retainRefreshFrom(connection);if(destroyed||generation!=expected)return;storage.write("connection",fresh.json().toString());refreshedConfig=fresh;
                }catch(Exception bootstrapUnavailable){}
                FeedTransport.Config candidate=refreshedConfig==null?new FeedTransport.Config(connection.json()).retainRefreshFrom(connection):refreshedConfig;
                if("fn_share".equals(candidate.remoteKind)&&System.currentTimeMillis()-capabilityCheckedAt>(candidate.refreshConfig==null?300000:21600000))try{
                    capabilityCheckedAt=System.currentTimeMillis();candidate.refreshConfig=transport.fetchRefreshConfig(candidate);if(destroyed||generation!=expected)return;storage.write("connection",candidate.json().toString());refreshedConfig=candidate;
                }catch(Exception capabilityUnavailable){}
                final FeedTransport.Config nextConfig=refreshedConfig;
                handler.post(()->{if(destroyed||generation!=expected)return;
                    if(regressiveSnapshot(result.data,readIdentity)){loading=false;setReadError("snapshot_older");if(awaitingSnapshot!=null){snapshotReadAttempts++;actionNotice=snapshotNotice();}if(continueManualQuery(nextConfig,result.channel))return;render();scheduleRefresh();return;}
                    if(nextConfig!=null)config=nextConfig;data=result.data;dataReadIdentity=readIdentity;channel=result.channel;loading=false;clearReadError();cacheWarning="";cacheAcceptedSnapshot(result,expected,readIdentity);observeRefreshChanges();
                    if(awaitingSnapshot!=null)reconcileSnapshotSync();else{
                    if(!activeRefreshId.isEmpty()&&data.refresh!=null&&activeRefreshId.equals(data.refresh.id)){reportedRefresh=data.refresh;if(reportedRefresh.terminal()){activeRefreshId="";actionNotice=completionNotice(reportedRefresh)+" 最新清单已同步。";}}
                    if(!activeRefreshId.isEmpty()&&android.os.SystemClock.elapsedRealtime()>=activeRefreshDeadline){refreshChanges.clear();activeRefreshId="";actionNotice="查询仍可能在 NAS 后台继续，先显示已取得的结果；可稍后更新清单。";}
                    if(activeRefreshId.isEmpty()){
                        FeedData.Refresh previous=reportedRefresh;reportedRefresh=data.refresh;
                        if(previous!=null&&reportedRefresh!=null&&!previous.id.equals(reportedRefresh.id)&&!actionNotice.contains("未强制查询平台"))actionNotice="";
                        if(actionNotice.startsWith("查询仍可能")&&reportedRefresh!=null&&reportedRefresh.terminal())actionNotice=reportedRefresh.state.equals("failed")?"NAS 后台查询未完成，已有包裹继续保留。":"查询已在 NAS 后台结束：成功 "+reportedRefresh.succeeded+"，失败 "+reportedRefresh.failed+"，跳过 "+reportedRefresh.skipped+"。";
                    }
                    }
                    if(continueManualQuery(null,channel))return;
                    if(actionNotice.startsWith("正在更新 NAS 清单"))actionNotice=config.refreshConfig!=null?"清单与远程查询连接已更新。点“向平台查询”可发起一轮查询。":"已取得 NAS 导出的清单；远程查询暂未就绪，此操作未强制查询平台。";
                    render();refreshOpenParcelDetail();scheduleRefresh();});
            }catch(Exception error){final String code=FeedTransport.errorCode(error);handler.post(()->{if(destroyed||generation!=expected)return;loading=false;if(pendingManualQuery){pendingManualQuery=false;actionNotice="联网查询连接未能确认，本次没有查询平台；已有清单保留。";}setReadError(code);if(awaitingSnapshot!=null){snapshotReadAttempts++;actionNotice=snapshotNotice();}render();scheduleRefresh();});}
        });
    }
    private void scheduleRefresh(){handler.removeCallbacks(periodicRefresh);if(resumed){long delay=!remoteRequestId.isEmpty()?5000L:snapshotSyncActive()?Math.min(Math.max(1,snapshotDeadline-System.currentTimeMillis()),FeedLogic.snapshotRetryMillis(snapshotReadAttempts,localChannel()&&lastError.isEmpty())):FeedLogic.pollSeconds(activeQuery(),localChannel()&&lastError.isEmpty())*1000L;handler.postDelayed(periodicRefresh,delay);}}
    private String cacheConnectionIdentity(){try{String endpoint=config.localUrl.isEmpty()?config.remoteUrl:config.localUrl;java.net.URI uri=new java.net.URI(endpoint).normalize();String identity=(config.localUrl.isEmpty()?config.remoteKind:"lan")+"\n"+uri.getScheme().toLowerCase(java.util.Locale.ROOT)+"://"+uri.getHost().toLowerCase(java.util.Locale.ROOT)+":"+ManagementActivity.port(uri)+(uri.getRawPath()==null?"":uri.getRawPath());return AppUpdater.hex(java.security.MessageDigest.getInstance("SHA-256").digest(identity.getBytes(java.nio.charset.StandardCharsets.UTF_8)));}catch(Exception unavailable){return "";}}
    private boolean regressiveSnapshot(FeedData incoming,String identity){if(data==null||identity.isEmpty()||!identity.equals(dataReadIdentity))return false;FeedData.Refresh before=data.refresh,after=incoming.refresh;return FeedLogic.snapshotRegresses(data.generatedAt,incoming.generatedAt,before==null?"":before.id,before==null?"":before.state,after==null?"":after.id,after==null?"":after.state);}
    private void cacheAcceptedSnapshot(FeedTransport.Result result,int expected,String identity){executor.execute(()->{if(destroyed||expected!=generation||data!=result.data)return;try{storage.write("feed",result.json);storage.write("feed_identity",identity);}catch(Exception cacheError){handler.post(()->{if(destroyed||expected!=generation||data!=result.data)return;cacheWarning=ReadFeedback.reason("cache");render();});}});}
    private long installedCode(){try{return AppUpdater.code(getPackageManager().getPackageInfo(getPackageName(),0));}catch(Exception ignored){return 0;}}
    private void autoCheckUpdate(boolean connectedNow){
        android.content.SharedPreferences prefs=getPreferences(MODE_PRIVATE);long now=System.currentTimeMillis(),installed=installedCode();
        if(!config.configured()||checkingUpdate||downloadingUpdate)return;
        if(!connectedNow&&!UpdatePolicy.shouldCheck(now,prefs.getLong("update_auto_attempt",0),prefs.getLong("update_auto_app",0),installed,true))return;
        prefs.edit().putLong("update_auto_attempt",now).putLong("update_auto_app",installed).apply();checkUpdate(false);
    }
    private void checkUpdate(boolean manual){
        if(checkingUpdate||downloadingUpdate){if(manual)Toast.makeText(this,downloadingUpdate?"正在下载并校验更新":"正在检查新版本",Toast.LENGTH_SHORT).show();return;}
        if(!config.configured()){if(manual)Toast.makeText(this,"请先配对家庭连接",Toast.LENGTH_SHORT).show();return;}
        checkingUpdate=true;if(manual)Toast.makeText(this,"正在检查新版本",Toast.LENGTH_SHORT).show();if(page.equals("mine"))render();final int expected=generation;final FeedTransport.Config connection=config;
        updateExecutor.execute(()->{try{AppUpdater.Release release=updater.check(connection);long current=installedCode();
            handler.post(()->{checkingUpdate=false;if(destroyed)return;if(expected!=generation){autoCheckUpdate(true);return;}acceptUpdate(release,current,manual);});
        }catch(Exception error){handler.post(()->{checkingUpdate=false;if(destroyed||expected!=generation)return;if(page.equals("mine"))render();if(manual)Toast.makeText(this,"暂时无法检查更新，当前版本可继续使用",Toast.LENGTH_LONG).show();});}});
    }
    private void acceptUpdate(AppUpdater.Release release,long installed,boolean manual){
        getPreferences(MODE_PRIVATE).edit().putLong("update_check",System.currentTimeMillis()).apply();
        if(release.versionCode>installed){availableRelease=release;pendingUpdatePrompt=UpdatePolicy.shouldPrompt(release.versionCode,installed,getPreferences(MODE_PRIVATE).getLong("update_auto_prompted",0),manual);if(manual)offerUpdate();else maybeOfferAutomaticUpdate();}
        else{availableRelease=null;pendingUpdatePrompt=false;if(manual)Toast.makeText(this,"当前已是最新版本",Toast.LENGTH_SHORT).show();}
        if(page.equals("mine"))render();
    }
    private void maybeOfferAutomaticUpdate(){
        if(!pendingUpdatePrompt||destroyed||!resumed||isFinishing()||!hasWindowFocus()||loading||activeQuery()||(openedDialog!=null&&openedDialog.isShowing())||(updateDialog!=null&&updateDialog.isShowing()))return;
        if(availableRelease==null||!UpdatePolicy.shouldPrompt(availableRelease.versionCode,installedCode(),getPreferences(MODE_PRIVATE).getLong("update_auto_prompted",0),false)){pendingUpdatePrompt=false;return;}
        offerUpdate();
    }
    private void offerUpdate(){
        if(availableRelease==null||isFinishing()||destroyed||(updateDialog!=null&&updateDialog.isShowing()))return;AppUpdater.Release release=availableRelease;
        pendingUpdatePrompt=false;getPreferences(MODE_PRIVATE).edit().putLong("update_auto_prompted",release.versionCode).apply();
        updateDialog=new AlertDialog.Builder(this).setTitle("全家取件 "+release.versionName+" 可更新").setMessage((release.notes.isEmpty()?"已有新版本，可直接覆盖升级并保留家庭连接。":release.notes)+"\n\n可稍后在‘我的 → App 更新’处理。下载后会核对文件和发布签名，由安卓系统确认安装。").setNegativeButton("稍后",null).setPositiveButton("下载更新",(dialog,which)->downloadUpdate(release)).create();
        updateDialog.setOnDismissListener(dialog->updateDialog=null);updateDialog.show();InteractionFeedback.applyTree(updateDialog.getWindow().getDecorView());
    }
    private void downloadUpdate(AppUpdater.Release release){
        if(downloadingUpdate)return;downloadingUpdate=true;if(page.equals("mine"))render();Toast.makeText(this,"正在下载并校验更新",Toast.LENGTH_LONG).show();
        updateExecutor.execute(()->{try{updater.download(this,config,release);handler.post(()->{if(destroyed)return;downloadingUpdate=false;if(page.equals("mine"))render();installUpdate();});}
            catch(Exception error){handler.post(()->{if(destroyed)return;downloadingUpdate=false;if(page.equals("mine"))render();Toast.makeText(this,"更新未通过下载或签名校验，当前 App 已保留",Toast.LENGTH_LONG).show();});}});
    }
    private void installUpdate(){
        if(!getPackageManager().canRequestPackageInstalls()){
            new AlertDialog.Builder(this).setTitle("允许全家取件安装更新").setMessage("安卓要求首次开启此来源的安装权限。开启后返回，点继续安装。").setNegativeButton("稍后",null).setPositiveButton("去开启",(dialog,which)->startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,Uri.parse("package:"+getPackageName())),41)).show();return;
        }
        try{Intent install=new Intent(Intent.ACTION_VIEW);install.setDataAndType(Uri.parse("content://com.familyparcel.app.updates/latest.apk"),"application/vnd.android.package-archive");install.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);startActivity(install);}catch(Exception error){Toast.makeText(this,"暂时无法打开系统安装器",Toast.LENGTH_LONG).show();}
    }
    private void importConnection(){Intent intent=new Intent(Intent.ACTION_OPEN_DOCUMENT);intent.setType("*/*");intent.addCategory(Intent.CATEGORY_OPENABLE);startActivityForResult(intent,40);}
    @Override protected void onActivityResult(int request,int result,Intent returned){super.onActivityResult(request,result,returned);if(request==41){if(getPackageManager().canRequestPackageInstalls())new AlertDialog.Builder(this).setTitle("更新已校验").setMessage("继续交给安卓系统安装。").setNegativeButton("稍后",null).setPositiveButton("继续安装",(d,w)->installUpdate()).show();return;}if(request!=40||result!=RESULT_OK||returned==null||returned.getData()==null)return;
        Uri uri=returned.getData();if(!"content".equals(uri.getScheme())){Toast.makeText(this,"请选择连接文件",Toast.LENGTH_SHORT).show();return;}
        executor.execute(()->{try{String json;try(InputStream input=getContentResolver().openInputStream(uri)){if(input==null)throw new Exception("invalid");json=FeedTransport.readBody(input,16384);}
            FeedTransport.Config parsed=new FeedTransport.Config(new JSONObject(json)).retainRefreshFrom(config);if(!parsed.configured())throw new Exception("invalid");storage.write("connection",parsed.json().toString());
            handler.post(()->{if(destroyed)return;generation++;refreshChanges.clear();pendingManualQuery=false;config=parsed;loading=false;activeRefreshId="";clearRemote();clearSnapshotSync();reportedRefresh=null;actionNotice="";Toast.makeText(this,"连接已导入",Toast.LENGTH_SHORT).show();pullSnapshot();autoCheckUpdate(true);});
        }catch(Exception error){handler.post(()->Toast.makeText(this,"连接文件无效，原连接已保留",Toast.LENGTH_LONG).show());}});
    }
    static String time(String raw){
        if(raw==null||raw.trim().isEmpty())return "来源未提供时间";
        String value=raw.trim();DateTimeFormatter display=DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");ZoneId zone=ZoneId.of("Asia/Shanghai");
        try{return display.format(Instant.parse(value).atZone(zone));}catch(Exception ignored){}
        try{return display.format(OffsetDateTime.parse(value).atZoneSameInstant(zone));}catch(Exception ignored){}
        try{return display.format(LocalDateTime.parse(value.replace(' ','T')));}catch(Exception ignored){}
        return value;
    }
    static boolean stale(String raw){try{return Instant.now().minusSeconds(900).isAfter(Instant.parse(raw));}catch(Exception ignored){return false;}}
}





