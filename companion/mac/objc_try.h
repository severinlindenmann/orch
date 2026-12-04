// orch Companion: run a block and hand back an Objective-C exception it raised instead of aborting (ORCH-3028).
// AVFAudio raises NSException (installTap with a format that does not match the hardware during a microphone
// switch); Swift do/catch cannot catch those, so without this the whole app aborts.
#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN
NSException *_Nullable orchTry(NS_NOESCAPE void (^block)(void));
NS_ASSUME_NONNULL_END
