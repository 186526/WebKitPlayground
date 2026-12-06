#import "WKOPrefs.h"

@interface WKOApp : NSObject
@property (nonatomic, copy) NSString *bundleID;
@property (nonatomic, copy) NSString *displayName;
@property (nonatomic, copy) NSString *primaryPath;
@property (nonatomic, copy) NSArray *paths;
@property (nonatomic, assign) BOOL isBrowser;
@end

// L1、L2-A、L2-B、L3 全部从这里取值。只读查询与写入都集中在本类。
@interface WKOPrefsModel : NSObject

@property (nonatomic, readonly) NSArray *apps;
@property (nonatomic, readonly) BOOL enabled;
@property (nonatomic, readonly) BOOL polyfillsHijack;

+ (instancetype)sharedModel;

- (void)reload;
- (WKOApp *)appForBundleID:(NSString *)bundleID;

- (NSString *)runStatusText;
- (NSInteger)enabledAppCount;
- (NSInteger)appCount;

- (BOOL)defaultEnabledForApp:(WKOApp *)app;
- (BOOL)isAppEnabled:(WKOApp *)app;
- (BOOL)hasExplicitValueForApp:(WKOApp *)app;
- (NSString *)statusLabelForApp:(WKOApp *)app;
- (NSString *)actualStateForApp:(WKOApp *)app;
- (NSInteger)hitCountForApp:(WKOApp *)app;

- (NSString *)overrideDirectoryState;
- (NSInteger)searchPathCount;
- (BOOL)frameworkPathDisabled;
- (BOOL)headerInjectionEnabled;
- (BOOL)basebinConfigReadable;

- (void)setEnabled:(BOOL)enabled;
- (void)setPolyfillsHijack:(BOOL)on;
- (void)setApp:(WKOApp *)app enabled:(BOOL)on;
- (void)resetApp:(WKOApp *)app;
- (void)resetAll;

@end

// 四个页面共用：viewWillAppear 重读模型并重建 specifier；
// 开关由框架按 cell 6 自建 PSSwitchTableCell，右侧值由 cell 4 的 PSTableCell
// 用 -setValue: 写出，按钮与选项行的点击由本类在 didSelect 里派发 buttonAction。
@interface WKOBaseListController : PSListController
- (NSArray *)buildSpecifierList;
- (void)refreshSpecifiers;
- (WKOPrefsModel *)model;
@end

@interface WKORootListController : WKOBaseListController
@end

@interface WKOAppListController : WKOBaseListController
@end

@interface WKOAppDetailController : WKOBaseListController
@end

@interface WKODiagnosticsController : WKOBaseListController
@end

// 四个控制器共用的 specifier 装配。
// cell 参数是 PSTableCellType 枚举值（见 WKOPrefsModel.m 的 WKOCell），不是类对象。
// WKOSpecifierValueKey 存右侧文案，由基类写到 PSTableCell 的 detailTextLabel；
// WKOSpecifierChoiceKey 标记选项行（存选项标识），WKOSpecifierSelectedKey 标记当前选中。
extern NSString *const WKOSpecifierValueKey;
extern NSString *const WKOSpecifierChoiceKey;
extern NSString *const WKOSpecifierSelectedKey;

@interface PSSpecifier (WKOBuild)
+ (instancetype)wkoGroupNamed:(NSString *)name footer:(NSString *)footer;
+ (instancetype)wkoGroupWithFooter:(NSString *)footer;
+ (instancetype)wkoValueRowNamed:(NSString *)name value:(NSString *)value identifier:(NSString *)identifier;
+ (instancetype)wkoSwitchRowNamed:(NSString *)name target:(id)target get:(SEL)get set:(SEL)set identifier:(NSString *)identifier;
+ (instancetype)wkoButtonRowNamed:(NSString *)name target:(id)target action:(SEL)action identifier:(NSString *)identifier;
+ (instancetype)wkoEditRowNamed:(NSString *)name placeholder:(NSString *)placeholder target:(id)target get:(SEL)get set:(SEL)set identifier:(NSString *)identifier;
+ (instancetype)wkoChoiceRowNamed:(NSString *)name selected:(BOOL)selected target:(id)target action:(SEL)action identifier:(NSString *)identifier;
+ (instancetype)wkoChildRowNamed:(NSString *)name value:(NSString *)value detailClass:(Class)detailClass bundleID:(NSString *)bundleID identifier:(NSString *)identifier;
@end
