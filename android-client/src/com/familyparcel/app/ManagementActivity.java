package com.familyparcel.app;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.net.URI;
import org.json.JSONObject;

/** Existing household management UI, confined to the paired NAS LAN origin. */
public final class ManagementActivity extends Activity {
    private WebView browser;
    private URI trusted;
    private QrImageActions imageActions;
    private boolean openedFamily;
    @Override public void onCreate(Bundle state){
        super.onCreate(state);String address="";
        try{FeedTransport.Config config=new FeedTransport.Config(new JSONObject(new SecureStore(this).read("connection")));
            URI local=new URI(config.localUrl);URI manage=new URI(config.managementUrl.isEmpty()?local.resolve("/?view=family").toString():config.managementUrl);
            if(FeedLogic.isPrivateHost(local.getHost())&&sameOrigin(local,manage)){trusted=local;address=manage.toString();}
        }catch(Exception ignored){}
        LinearLayout shell=new LinearLayout(this);shell.setOrientation(LinearLayout.VERTICAL);shell.setBackgroundColor(VisualStyle.CANVAS);
        shell.setOnApplyWindowInsetsListener((v,insets)->{v.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());return insets;});
        LinearLayout head=new LinearLayout(this);head.setGravity(Gravity.CENTER_VERTICAL);head.setPadding(dp(15),dp(8),dp(10),dp(8));
        TextView title=new TextView(this);title.setText("家人与平台账号");title.setTextSize(20);try{title.setTypeface(getResources().getFont(R.font.family_round),Typeface.BOLD);}catch(Exception ignored){title.setTypeface(Typeface.DEFAULT,Typeface.BOLD);}title.setTextColor(VisualStyle.INK);head.addView(title,new LinearLayout.LayoutParams(0,-2,1));
        Button close=new Button(this);close.setText("×");close.setTextSize(26);close.setContentDescription("关闭家人与平台账号");close.setOnClickListener(v->finish());head.addView(close,new LinearLayout.LayoutParams(dp(52),dp(48)));shell.addView(head);
        TextView note=new TextView(this);note.setText("家庭 Wi-Fi 管理 · 丰巢可短信验证；同机扫码请长按二维码保存，再到官方 App 从相册识码（以官方支持为准）");note.setTextSize(14);note.setTextColor(VisualStyle.MUTED);note.setPadding(dp(16),dp(4),dp(16),dp(9));shell.addView(note);
        browser=new WebView(this);browser.setBackgroundColor(VisualStyle.CANVAS);
        WebSettings settings=browser.getSettings();settings.setJavaScriptEnabled(true);settings.setDomStorageEnabled(true);settings.setAllowFileAccess(false);settings.setAllowContentAccess(false);settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);settings.setJavaScriptCanOpenWindowsAutomatically(false);settings.setSupportMultipleWindows(false);settings.setSafeBrowsingEnabled(true);
        imageActions=new QrImageActions(this,browser,trusted);browser.setOnLongClickListener(view->imageActions.longClick());
        browser.setWebViewClient(new WebViewClient(){
            @Override public void onPageFinished(WebView view,String url){try{if(!openedFamily&&trusted!=null&&sameOrigin(trusted,new URI(url))){openedFamily=true;
                String phone=getIntent().getStringExtra("phone_id"),provider=getIntent().getStringExtra("provider"),account=getIntent().getStringExtra("account_id");
                // This opens saved-account management or read-only history only.
                // It must never start login, send SMS, restore or query a platform.
                if(account!=null&&account.matches("[A-Za-z0-9_-]{1,100}")){
                    String method=getIntent().getBooleanExtra("account_history",false)?"showAccountHistory":"manageFamilyAccount";
                    String script="(()=>{let n=0;const t=setInterval(()=>{const ui=window.FamilyParcelUI;if(ui&&typeof ui.hasAccount==='function'&&ui.hasAccount("+JSONObject.quote(account)+")&&typeof ui["+JSONObject.quote(method)+"]==='function'){clearInterval(t);ui["+JSONObject.quote(method)+"]("+JSONObject.quote(account)+");}else if(++n>=40)clearInterval(t);},250)})()";
                    view.evaluateJavascript(script,null);
                }else if(phone!=null&&phone.matches("[A-Za-z0-9_-]{1,100}")&&provider!=null&&provider.matches("cainiao|fengchao|jd|pdd")){
                    String script="(()=>{let n=0;const t=setInterval(()=>{document.querySelector('button[data-nav=family]')?.click();const ui=window.FamilyParcelUI;if(ui&&typeof ui.manageFamilyPhone==='function'&&document.querySelector('[data-phone-id='+JSON.stringify("+JSONObject.quote(phone)+")+']')){clearInterval(t);ui.manageFamilyPhone("+JSONObject.quote(phone)+","+JSONObject.quote(provider)+");}else if(++n>=20)clearInterval(t);},250)})()";
                    view.evaluateJavascript(script,null);
                }else view.evaluateJavascript("document.querySelector('button[data-nav=family]')?.click()",null);
            }}catch(Exception ignored){}}
            @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest request){
                try{URI target=new URI(request.getUrl().toString());if(trusted!=null&&sameOrigin(trusted,target))return false;
                    String scheme=target.getScheme()==null?"":target.getScheme().toLowerCase(java.util.Locale.ROOT),host=target.getHost()==null?"":target.getHost().toLowerCase(java.util.Locale.ROOT);
                    boolean official=scheme.equals("https")&&(host.equals("jd.com")||host.endsWith(".jd.com")||host.equals("taobao.com")||host.endsWith(".taobao.com")||host.equals("cainiao.com")||host.endsWith(".cainiao.com")||host.equals("pinduoduo.com")||host.endsWith(".pinduoduo.com")||host.equals("yangkeduo.com")||host.endsWith(".yangkeduo.com"));
                    boolean app=scheme.equals("openapp.jdmobile")||scheme.equals("taobao")||scheme.equals("cainiao")||scheme.equals("pinduoduo");
                    if(request.isForMainFrame()&&request.hasGesture()&&(official||app)){startActivity(new Intent(Intent.ACTION_VIEW,request.getUrl()));return true;}
                    if(request.isForMainFrame())android.widget.Toast.makeText(ManagementActivity.this,"请在官方 App 完成验证；同机可长按二维码保存",android.widget.Toast.LENGTH_LONG).show();
                }catch(Exception e){android.widget.Toast.makeText(ManagementActivity.this,"未找到对应官方 App，可长按二维码保存到相册",android.widget.Toast.LENGTH_LONG).show();}return true;
            }
            @Override public void onReceivedError(WebView view,WebResourceRequest request,WebResourceError error){if(request.isForMainFrame())view.loadData("<html><meta charset='utf-8'><body style='font-family:sans-serif;padding:24px;color:#153c37'><h2>请连接家庭 Wi-Fi</h2><p>外网可查看包裹；添加家人号码和平台登录，请回到家里网络后操作。</p></body></html>","text/html","UTF-8");}
        });
        shell.addView(browser,new LinearLayout.LayoutParams(-1,0,1));InteractionFeedback.applyTree(head);setContentView(shell);
        if(address.isEmpty())note.setText("请先在家庭 Wi-Fi 配对连接");else browser.loadUrl(address);
    }
    static boolean sameOrigin(URI a,URI b){return a.getScheme()!=null&&a.getScheme().equalsIgnoreCase(b.getScheme())&&a.getHost()!=null&&a.getHost().equalsIgnoreCase(b.getHost())&&port(a)==port(b)&&b.getUserInfo()==null;}
    static int port(URI value){return value.getPort()==-1?("https".equalsIgnoreCase(value.getScheme())?443:80):value.getPort();}
    private int dp(int value){return(int)(getResources().getDisplayMetrics().density*value+.5f);}
    @Override public void onBackPressed(){if(browser!=null&&browser.canGoBack())browser.goBack();else super.onBackPressed();}
    @Override protected void onDestroy(){if(imageActions!=null)imageActions.close();if(browser!=null){browser.stopLoading();browser.destroy();}super.onDestroy();}
}
