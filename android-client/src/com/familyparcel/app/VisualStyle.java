package com.familyparcel.app;

/** Stable local presentation palette. No identity, status or network inference. */
final class VisualStyle {
    static final int INK=0xFF182B40,TEAL=0xFF087F75,CANVAS=0xFFF2F5F9,MUTED=0xFF506479;
    static final int PEACH=0xFFE4EDF5,MINT=0xFFE7F3EF,LILAC=0xFFEAF0F7,BLUE=0xFFE4EDF5;
    static final int DEEP_TEAL=0xFF0A514D;
    static final int PHONE_INK=0xFF345469,NOTE_FILL=0xFFEDF1F7,NOTE_INK=0xFF4A5171;
    static final int PICKUP_FILL=0xFFE6F4EF,PICKUP_LINE=0xFFC5DED4;
    static int text(int color,int sp){return color==TEAL&&sp<20?DEEP_TEAL:color;}
    static final int MILK=0xFFF9FBFD,RED=0xFFB42335,RED_FILL=0xFFFFF0EF;
    private static final int[] VENUES={0xFFF3F7FA,0xFFF1F7F5,0xFFF4F5FA,0xFFF0F6FA,0xFFF7F6F2};
    static int page(String page){return "family".equals(page)?LILAC:"logistics".equals(page)?BLUE:"mine".equals(page)?MINT:PEACH;}
    static int venue(String group){return VENUES[Math.floorMod(group==null?0:group.hashCode(),VENUES.length)];}
    static int mix(int a,int b,float fraction){float f=Math.max(0,Math.min(1,fraction));int r=Math.round(((a>>16)&255)*(1-f)+((b>>16)&255)*f),g=Math.round(((a>>8)&255)*(1-f)+((b>>8)&255)*f),blue=Math.round((a&255)*(1-f)+(b&255)*f);return 0xFF000000|(r<<16)|(g<<8)|blue;}
}
