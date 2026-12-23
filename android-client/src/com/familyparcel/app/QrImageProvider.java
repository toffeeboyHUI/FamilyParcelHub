package com.familyparcel.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.File;
import java.io.FileNotFoundException;

/** Explicit system share grants expose this image only, never application data directories. */
public final class QrImageProvider extends ContentProvider {
    @Override public boolean onCreate(){return true;}
    private File image(Uri uri)throws FileNotFoundException{String name=uri.getLastPathSegment();if(!"com.familyparcel.app.qr".equals(uri.getAuthority())||name==null||!name.matches("login-qr-[a-f0-9]{32}\\.png")||!uri.getPath().equals("/"+name))throw new FileNotFoundException();File file=new File(getContext().getCacheDir(),name);if(!file.isFile()||System.currentTimeMillis()-file.lastModified()>900000)throw new FileNotFoundException();return file;}
    @Override public ParcelFileDescriptor openFile(Uri uri,String mode)throws FileNotFoundException{if(!"r".equals(mode))throw new FileNotFoundException();return ParcelFileDescriptor.open(image(uri),ParcelFileDescriptor.MODE_READ_ONLY);}
    @Override public String getType(Uri uri){return "image/png";}
    @Override public Cursor query(Uri uri,String[] projection,String selection,String[] args,String sort){try{File file=image(uri);MatrixCursor result=new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE},1);result.addRow(new Object[]{"登录二维码.png",file.length()});return result;}catch(Exception error){return null;}}
    @Override public Uri insert(Uri uri,ContentValues values){throw new UnsupportedOperationException();}
    @Override public int update(Uri uri,ContentValues values,String selection,String[] args){throw new UnsupportedOperationException();}
    @Override public int delete(Uri uri,String selection,String[] args){throw new UnsupportedOperationException();}
}
