using System;
using System.IO;
using System.Windows;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;

class Logo {
    [STAThread]
    static void Main(string[] argv) {
        int[] sizes = {16, 24, 32, 48, 64, 128, 256};
        using(var output = new BinaryWriter(File.Create(argv[1]))) {
            output.Write((short)0); output.Write((short)1); output.Write((short)sizes.Length);
            int start = 6 + sizes.Length * 16;
            var images = new MemoryStream();
            foreach(int n in sizes) {
                FrameworkElement view;
                using(var input = File.OpenRead(argv[0])) view = (FrameworkElement)XamlReader.Load(input);
                view.Measure(new Size(n, n)); view.Arrange(new Rect(0, 0, n, n)); view.UpdateLayout();
                var bitmap = new RenderTargetBitmap(n, n, 96, 96, PixelFormats.Pbgra32);
                bitmap.Render(view);
                var png = new PngBitmapEncoder();
                png.Frames.Add(BitmapFrame.Create(bitmap));
                using (var ms = new MemoryStream()) {
                    png.Save(ms);
                    output.Write((byte)n); output.Write((byte)n); output.Write((short)0);
                    output.Write((short)1); output.Write((short)32);
                    output.Write((int)ms.Length); output.Write(start + (int)images.Length);
                    ms.WriteTo(images);
                }
            }
            output.Write(images.ToArray());
        }
    }
}
