using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;

public static class FolderPicker {
    [ComImport, Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")]
    class Dialog {}
    [ComImport, Guid("42F85136-DB7E-439C-85F1-E4075D135FC8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface FileDialog {
        [PreserveSig] int Show(IntPtr owner);
        void SetFileTypes(); void SetFileTypeIndex(); void GetFileTypeIndex(); void Advise(); void Unadvise();
        void SetOptions(uint options); void GetOptions(out uint options);
        void SetDefaultFolder(); void SetFolder(ShellItem folder); void GetFolder(); void GetCurrentSelection();
        void SetFileName(); void GetFileName();
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
        void SetOkButtonLabel(); void SetFileNameLabel();
        void GetResult(out ShellItem item);
    }
    [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ShellItem {
        void BindToHandler(); void GetParent();
        void GetDisplayName(uint mode, [MarshalAs(UnmanagedType.LPWStr)] out string name);
    }
    [DllImport("shell32.dll", CharSet=CharSet.Unicode, PreserveSig=false, ExactSpelling=true)]
    static extern void SHCreateItemFromParsingName(string path, IntPtr ctx, ref Guid id, out ShellItem item);

    public static string Choose(Window owner, string title, string start) {
        FileDialog dialog = (FileDialog)new Dialog();
        ShellItem initial = null, chosen = null;
        try {
            uint flags;
            dialog.GetOptions(out flags);
            dialog.SetOptions(flags | 32 | 64 | 2048);
            dialog.SetTitle(title);
            if(!String.IsNullOrEmpty(start) && Directory.Exists(start)) {
                var id = typeof(ShellItem).GUID;
                SHCreateItemFromParsingName(start, IntPtr.Zero, ref id, out initial);
                dialog.SetFolder(initial);
            }
            int code = dialog.Show(new WindowInteropHelper(owner).Handle);
            if(code == unchecked((int)0x800704C7)) return null;
            Marshal.ThrowExceptionForHR(code);
            dialog.GetResult(out chosen);
            string path;
            chosen.GetDisplayName(0x80058000, out path);
            return path;
        } finally {
            if(chosen != null) Marshal.ReleaseComObject(chosen);
            if(initial != null) Marshal.ReleaseComObject(initial);
            Marshal.ReleaseComObject(dialog);
        }
    }
}
