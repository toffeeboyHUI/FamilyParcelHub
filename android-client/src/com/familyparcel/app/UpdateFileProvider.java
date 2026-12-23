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

/** Only the verified APK may be granted to Android's package installer. No directory browsing. */
public final class UpdateFileProvider extends ContentProvider {
    @Override public boolean onCreate(){return true;}
    private File apk(Uri uri)throws FileNotFoundException{if(!"com.familyparcel.app.updates".equals(uri.getAuthority())||!"/latest.apk".equals(uri.getPath()))throw new FileNotFoundException();return new File(getContext().getCacheDir(),"verified-update.apk");}
    @Override public ParcelFileDescriptor openFile(Uri uri,String mode)throws FileNotFoundException{if(!"r".equals(mode))throw new FileNotFoundException();return ParcelFileDescriptor.open(apk(uri),ParcelFileDescriptor.MODE_READ_ONLY);}
    @Override public String getType(Uri uri){return "application/vnd.android.package-archive";}
    @Override public Cursor query(Uri uri,String[] projection,String selection,String[] args,String sort){try{File file=apk(uri);String[] names=projection==null?new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE}:projection;MatrixCursor result=new MatrixCursor(names,1);Object[] values=new Object[names.length];for(int i=0;i<names.length;i++)values[i]=OpenableColumns.DISPLAY_NAME.equals(names[i])?"全家取件更新.apk":OpenableColumns.SIZE.equals(names[i])?file.length():null;result.addRow(values);return result;}catch(Exception error){return null;}}
    @Override public Uri insert(Uri uri,ContentValues values){throw new UnsupportedOperationException();}
    @Override public int update(Uri uri,ContentValues values,String selection,String[] args){throw new UnsupportedOperationException();}
    @Override public int delete(Uri uri,String selection,String[] args){throw new UnsupportedOperationException();}
}
