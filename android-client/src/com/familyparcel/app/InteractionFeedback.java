package com.familyparcel.app;

import android.animation.ObjectAnimator;
import android.animation.StateListAnimator;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.HapticFeedbackConstants;
import android.view.View;
import android.view.ViewGroup;
import java.util.WeakHashMap;

/** Feedback decorates native controls without replacing their semantic surface or click listener. */
final class InteractionFeedback {
    private static final WeakHashMap<View, Boolean> decorated=new WeakHashMap<>();
    private InteractionFeedback(){}
    static void applyTree(View view){
        if(view instanceof android.webkit.WebView)return;
        if(view.isClickable()&&!(view instanceof android.widget.EditText)&&!(view instanceof android.widget.Spinner))apply(view);
        if(view instanceof ViewGroup){ViewGroup group=(ViewGroup)view;for(int i=0;i<group.getChildCount();i++)applyTree(group.getChildAt(i));}
    }
    static void apply(View view){
        if(decorated.containsKey(view))return;decorated.put(view,true);
        float density=view.getResources().getDisplayMetrics().density;
        GradientDrawable mask=new GradientDrawable();mask.setColor(Color.WHITE);mask.setCornerRadius(15*density);
        view.setForeground(new RippleDrawable(ColorStateList.valueOf(0x42167e74),null,mask));
        StateListAnimator states=new StateListAnimator();
        states.addState(new int[]{-android.R.attr.state_enabled},ObjectAnimator.ofFloat(view,"alpha",.42f).setDuration(90));
        states.addState(new int[]{android.R.attr.state_pressed},ObjectAnimator.ofFloat(view,"alpha",.68f).setDuration(60));
        states.addState(new int[]{},ObjectAnimator.ofFloat(view,"alpha",1f).setDuration(130));
        view.setStateListAnimator(states);
        view.setFocusable(true);
    }
    static void selection(View view){
        // No IGNORE flags: respect the user's system haptic setting and device support.
        view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
    }
    static void success(View view){
        view.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP);
        view.announceForAccessibility("取件码已复制");
    }
}
