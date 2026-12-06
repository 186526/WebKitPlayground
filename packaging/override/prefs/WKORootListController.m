#import "WKOPrefsModel.h"

@implementation WKORootListController

- (instancetype)init {
    self = [super init];
    if (self) {
        self.title = @"WebKit 覆盖";
    }
    return self;
}

- (NSArray *)buildSpecifierList {
    WKOPrefsModel *model = [self model];
    NSMutableArray *list = [NSMutableArray array];

    [list addObject:[PSSpecifier wkoGroupNamed:@"运行概览"
                                        footer:@"总开关关闭时全部恢复系统引擎。"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"运行状态"
                                            value:[model runStatusText]
                                       identifier:@"run-status"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"生效数量"
                                            value:[NSString stringWithFormat:@"%ld 个应用", (long)[model enabledAppCount]]
                                       identifier:@"enabled-count"]];
    [list addObject:[PSSpecifier wkoSwitchRowNamed:@"启用 WebKit 覆盖"
                                            target:self
                                               get:@selector(readPreferenceValue:)
                                               set:@selector(setPreferenceValue:specifier:)
                                        identifier:@"enabled"]];

    [list addObject:[PSSpecifier wkoGroupNamed:@"应用管理"
                                        footer:@"修改单个应用后重开该应用生效。"]];
    [list addObject:[PSSpecifier wkoChildRowNamed:@"管理应用列表"
                                            value:[NSString stringWithFormat:@"已生效 %ld 个", (long)[model enabledAppCount]]
                                      detailClass:[WKOAppListController class]
                                         bundleID:nil
                                       identifier:@"app-list"]];

    [list addObject:[PSSpecifier wkoGroupNamed:@"兼容与诊断"
                                        footer:@"Safari 开启后会闪退。"]];
    [list addObject:[PSSpecifier wkoSwitchRowNamed:@"启用 Polyfills 劫持"
                                            target:self
                                               get:@selector(readPreferenceValue:)
                                               set:@selector(setPreferenceValue:specifier:)
                                        identifier:@"polyfills"]];
    [list addObject:[PSSpecifier wkoChildRowNamed:@"诊断与内部状态"
                                            value:@"只读"
                                      detailClass:[WKODiagnosticsController class]
                                         bundleID:nil
                                       identifier:@"diagnostics"]];

    [list addObject:[PSSpecifier wkoGroupWithFooter:@"恢复后需重开你修改过的应用。"]];
    [list addObject:[PSSpecifier wkoButtonRowNamed:@"重置设置"
                                            target:self
                                            action:@selector(confirmReset:)
                                        identifier:@"reset"]];
    return list;
}

- (id)readPreferenceValue:(PSSpecifier *)specifier {
    if ([[specifier propertyForKey:@"id"] isEqualToString:@"polyfills"]) {
        return @([[self model] polyfillsHijack]);
    }
    return @([[self model] enabled]);
}

- (void)setPreferenceValue:(id)value specifier:(PSSpecifier *)specifier {
    if ([[specifier propertyForKey:@"id"] isEqualToString:@"polyfills"]) {
        [self writePolyfills:[value boolValue]];
        return;
    }
    [[self model] setEnabled:[value boolValue]];
    [self refreshSpecifiers];
}

- (void)writePolyfills:(BOOL)value {
    WKOPrefsModel *model = [self model];
    if (!value) {
        [model setPolyfillsHijack:NO];
        [self refreshSpecifiers];
        return;
    }
    if ([model polyfillsHijack]) {
        [self refreshSpecifiers];
        return;
    }
    WKOApp *safari = [model appForBundleID:@"com.apple.mobilesafari"];
    if (!safari || ![model isAppEnabled:safari]) {
        [model setPolyfillsHijack:YES];
        [self refreshSpecifiers];
        return;
    }
    UIAlertController *alert = [UIAlertController
        alertControllerWithTitle:nil
                         message:@"开启后 Safari 会闪退，确认为你选中的环境开启吗？"
                  preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"确认开启"
                                              style:UIAlertActionStyleDestructive
                                            handler:^(UIAlertAction *action) {
        [model setPolyfillsHijack:YES];
        [self refreshSpecifiers];
    }]];
    [alert addAction:[UIAlertAction actionWithTitle:@"取消"
                                              style:UIAlertActionStyleCancel
                                            handler:^(UIAlertAction *action) {
        [self refreshSpecifiers];
    }]];
    [self presentViewController:alert animated:YES completion:nil];
}

- (void)confirmReset:(PSSpecifier *)specifier {
    UIAlertController *alert = [UIAlertController
        alertControllerWithTitle:nil
                         message:@"将清除所有应用自定义设置，确认重置吗？"
                  preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"确认重置"
                                              style:UIAlertActionStyleDestructive
                                            handler:^(UIAlertAction *action) {
        [[self model] resetAll];
        [self refreshSpecifiers];
    }]];
    [alert addAction:[UIAlertAction actionWithTitle:@"取消"
                                              style:UIAlertActionStyleCancel
                                            handler:nil]];
    [self presentViewController:alert animated:YES completion:nil];
}

@end
