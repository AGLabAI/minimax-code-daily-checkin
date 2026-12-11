// vision_ocr.m — 使用 macOS 内置 Vision 框架做屏幕文字识别。
//
// 用途：MiniMax Code 客户端会话变长后，无障碍树遍历可能超时够不到签到面板，
//      此时用像素级 OCR 兜底读取面板状态（并给出可点击坐标）。
//
// 用法: vision_ocr <图片路径> [x y w h] [放大倍数]
//       裁剪参数为图片像素坐标（省略则整图）；放大倍数用于提升小字号中文识别率，
//       输出坐标仍以原图像素为准。
// 输出: JSON 数组，每项 {"text":..,"conf":0.0-1.0,"x":..,"y":..,"w":..,"h":..}
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#import <Vision/Vision.h>

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc < 2) { fprintf(stderr, "usage: vision_ocr <image> [x y w h]\n"); return 2; }
        NSString *path = [NSString stringWithUTF8String:argv[1]];

        NSURL *url = [NSURL fileURLWithPath:path];
        CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
        if (!src) { fprintf(stderr, "无法读取图片: %s\n", argv[1]); return 3; }
        CGImageRef cg = CGImageSourceCreateImageAtIndex(src, 0, NULL);
        CFRelease(src);
        if (!cg) { fprintf(stderr, "无法解码图片\n"); return 3; }

        size_t imgW = CGImageGetWidth(cg);
        size_t imgH = CGImageGetHeight(cg);
        double cropX = 0, cropY = 0, cropW = (double)imgW, cropH = (double)imgH;
        if (argc >= 6) {
            cropX = atof(argv[2]); cropY = atof(argv[3]);
            cropW = atof(argv[4]); cropH = atof(argv[5]);
            if (cropX < 0) cropX = 0;
            if (cropY < 0) cropY = 0;
            if (cropX + cropW > (double)imgW) cropW = (double)imgW - cropX;
            if (cropY + cropH > (double)imgH) cropH = (double)imgH - cropY;
            if (cropW <= 1 || cropH <= 1) {
                cropX = 0; cropY = 0; cropW = (double)imgW; cropH = (double)imgH;
            }
        }

        // 可选放大：小字号中文在放大后识别率明显提升
        double scale = 2.0;
        if (argc >= 7) {
            scale = atof(argv[6]);
            if (scale < 1.0) scale = 1.0;
            if (scale > 4.0) scale = 4.0;
        }
        CGImageRef work = cg;
        if (scale > 1.01) {
            size_t w = (size_t)(cropW * scale), h = (size_t)(cropH * scale);
            CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
            CGContextRef ctx = CGBitmapContextCreate(NULL, w, h, 8, 0, cs,
                                                     kCGImageAlphaPremultipliedFirst | kCGBitmapByteOrder32Host);
            CGColorSpaceRelease(cs);
            if (ctx) {
                CGContextSetInterpolationQuality(ctx, kCGInterpolationHigh);
                CGContextDrawImage(ctx, CGRectMake(0, 0, (CGFloat)w, (CGFloat)h),
                                   CGImageCreateWithImageInRect(cg, CGRectMake(cropX, cropY, cropW, cropH)));
                work = CGBitmapContextCreateImage(ctx);
                CGContextRelease(ctx);
            }
        }

        VNImageRequestHandler *handler =
            [[VNImageRequestHandler alloc] initWithCGImage:work options:@{}];
        VNRecognizeTextRequest *req = [[VNRecognizeTextRequest alloc] init];
        req.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        req.usesLanguageCorrection = NO;   // 保留原始字形，便于精确匹配
        req.recognitionLanguages = @[@"zh-Hans", @"en-US"];

        NSError *rerr = nil;
        [handler performRequests:@[req] error:&rerr];
        if (rerr) {
            fprintf(stderr, "OCR 失败: %s\n", rerr.localizedDescription.UTF8String);
            CGImageRelease(cg);
            return 4;
        }

        NSMutableArray *out = [NSMutableArray array];
        for (VNRecognizedTextObservation *obs in req.results) {
            VNRecognizedText *best = [[obs topCandidates:1] firstObject];
            if (!best) continue;
            NSString *t = best.string;
            if (t.length == 0) continue;
            CGRect bb = [obs boundingBox];   // 归一化，左下角原点
            CGFloat px = cropX + bb.origin.x * cropW;
            CGFloat py = cropY + (1.0 - bb.origin.y - bb.size.height) * cropH;
            CGFloat pw = bb.size.width * cropW;
            CGFloat ph = bb.size.height * cropH;
            [out addObject:@{
                @"text": t,
                @"conf": @(best.confidence),
                @"x": @(px), @"y": @(py), @"w": @(pw), @"h": @(ph)
            }];
        }
        if (work != cg) CGImageRelease(work);
        CGImageRelease(cg);

        NSData *json = [NSJSONSerialization dataWithJSONObject:out options:0 error:nil];
        fputs([[[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding] UTF8String], stdout);
        return 0;
    }
}
