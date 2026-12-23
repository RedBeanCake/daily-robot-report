"""Evidence facets, not per-paper labels. Patterns operate on English abstract sentences."""
from collections import Counter
import re

TOPICS = {
    'world': ('具身世界模型', '给定一个动作，预测的未来能否用来决策？',
              '先看预测对象，再看谁使用预测。视频可以充当模拟器，特征可以给规划器计分，两者都要检验动作改变时模型是否跟着改变。'),
    'wam': ('世界动作模型', '控制器生成动作时，未来信息从哪里来？',
            '沿着训练与执行两条路径阅读。区分联合采样、未来特征监督和只在训练时使用的教师，再看动作编码、延迟与记忆如何限制闭环。'),
    'memory': ('具身记忆', '当关键线索离开视野，策略怎样判断下一步？',
               '把写入、更新和读取分开看。保留物体位置和记住任务做到哪一步，需要不同的干预实验。'),
    'vla': ('视觉语言动作模型', '怎样在有限的决策时间内保留操作所需的信息？',
            '聚焦推理开销。视觉端减少输入、动作端压缩生成步数和改变观测频率，会分别改变可见信息、生成误差与反馈延迟。'),
}

# Route names are stable within a schema revision. No dates, IDs or popularity signals.
ROUTES = {
    '模拟与反事实检验': ('world', '让生成器接受动作或策略输入，考察不同动作下的场景演化。', '画面逼真无法保证失败事件被保留，需在相同起点回放。'),
    '潜空间动力学': ('world', '预测状态特征的变化，为可达性或目标距离提供信号。', '离线轨迹可能只覆盖专家动作。可用同起点的动作扰动检查。'),
    '闭环规划与搜索': ('world', '以模型推演的代价选择动作，在真实反馈后重规划。', '重复搜索也会放大代价偏差，需同时报告规划预算与执行进度。'),
    '策略评测与失效诊断': ('world', '把模型当作待校验的评测器，检查预测与真实执行的一致性。', '策略排序、逐次试验判定与失败检出是三种不同的评测目标。'),
    '视频与动作联合生成': ('wam', '把观测和动作放入共同的生成过程，学习二者的耦合。', '需检查执行时是否生成视频、是否回填新观测及两种输出是否一致。'),
    '动作的视觉编码': ('wam', '把控制量写成能由视觉生成器处理的空间表示，再解码为动作。', '应将编码与解码误差从预测误差中拆开。'),
    '未来特征与动作预测': ('wam', '预测或对齐未来的特征，用它们约束动作分支或为动作提供条件。', '区分训练监督与部署输入，并检查未来信息是否只在训练时可见。'),
    '训练期教师与蒸馏': ('wam', '将预测模型的知识迁移给独立策略，分开核算训练和部署代价。', '需核对部署时是否仍运行教师或视频骨干。'),
    '策略的历史状态': ('wam', '将历史观测或任务进度带入后续的世界与动作预测。', '需与等长上下文对照，避免把更多输入带来的收益归给记忆结构。'),
    '导航轨迹与空间线索': ('memory', '保存路径、视点或环境状态，在之后的导航决策中再次利用。', '路径可回放并不保证环境变化后仍可通行。'),
    '操作中的状态保持': ('memory', '压缩历史观测，跨控制步维护物体或任务状态。', '遮挡、重复动作和任务切换要分开验证，注意过期状态。'),
    '视觉令牌筛选': ('vla', '在视觉编码或融合阶段减少送入后续层的视觉令牌。', '核对筛选自身成本，以及接触瞬间小物体线索是否丢失。'),
    '动作采样加速': ('vla', '减少动作生成所需的迭代或复用前一步计算。', '单步耗时不含完整传感器到动作链路，硬件与块长度需对齐。'),
    '执行节奏与反馈': ('vla', '调整预测和执行的交叠，或动态选择何时重新观测。', '需在相同延迟下对比扰动后恢复，避免只看吞吐量。'),
}

# Second condition for each role comes from a research setting, not a generic backbone.
SETTINGS = {
    '机器人操作': r'manipulat|grasp|robot polic|robot action|robotic polic|robot control|robot learning|libero|robotwin',
    '具身导航': r'navigat|wayfinding|object goal',
    '人形运动': r'humanoid|biped|whole body',
    '足式移动': r'locomotion|quadruped|legged robot',
    '自动驾驶': r'autonomous driv|driving polic|traffic scenario',
    '灵巧手': r'dexterous|in hand|multi finger',
    '人类姿态': r'human pose|human motion|body pose|body motion|full body|human bod|hand pose',
    '第一视角': r'egocentric|first person',
    '具身策略': r'vision language action|\bvlas?\b|world action|\bwams?\b|embodied (?:polic|control)',
    '语言智能体': r'language agents?|llm agents?|agentic llm|tool use|tool calling',
}
ASPECTS = {
    '视觉令牌压缩': r'(?:tokens?|visual).{0,32}(?:prun|sparsif|compression|reduction)|prun.{0,28}(?:visual|token)',
    '目标条件规划': r'goal conditioned|goal reaching|visual planning|planning horizon|model predictive control|action sequences?.{0,25}plann',
    '执行反馈': r'execution feedback|replann|re planning|closed loop planning|planning budget|stalled|early stopping',
    '记忆与消歧': r'native memor|streaming memor|memory recurrent|visual memor|episodic memor|memory bank|historical (?:context|observ|frame)|(?:history|memor).{0,32}(?:polic|manipulat|action)|partial observab|task state|long term memor|working memor|memory augment',
    '动作条件预测': r'action condition|action controll|conditioned on (?:candidate )?action|action fidel|action respons|given (?:an? )?action',
    '策略评测': r'policy evaluat|evaluat.{0,25}(?:robot )?policies|evaluat.{0,24}world models?|failure fidel|policy rank|world model evaluat',
    '潜空间预测': r'future dynamics directly in|latent world|jepa|latent (?:state|dynamics|prediction|representation)|predict.{0,20}(?:semantic|future feature|latent)',
    '联合建模': r'joint (?:distribution|generat|predict|model).{0,80}(?:action|video)|jointly (?:predict|generate|denoise|model).{0,65}(?:video|observations|frames|visual).{0,45}actions?|joint video (?:and )?action|video and action (?:jointly|together)|video action (?:generation|prediction)',
    '视动空间编码': r'action panel|visual action (?:map|representation)|canonical (?:coordinate|body) map|body.{0,30}(?:map|image).{0,40}representation|actions? as pixels|pixel aligned.{0,45}action',
    '姿态恢复': r'pose (?:recovery|reconstruction|estimat)|(?:reconstruct|recover|estimat|predict).{0,35}(?:body pose|body motion|full body|human pose)|motion capture|body tracking',
    '触觉融合': r'tactile|visuotactile|visuo tactile',
    '策略蒸馏': r'distill.{0,46}(?:polic|action|world|video)|(?:polic|action|world|video).{0,45}(?:distill|teacher)|training time teacher',
    '异步控制': r'asynchronous|execution horizon|action chunking|action horizon|inference delay',
    '少步生成': r'one step|single step|few step|denoising steps|sampling steps',
    '仿真迁移': r'sim to real|sim2real|simulation to real|real to sim',
    '跨本体迁移': r'cross embodiment|embodiment transfer|across embodiments',
    '人类示范迁移': r'human demonstration|human videos?|egocentric (?:human )?videos?',
    '失败监测': r'failure (?:detection|prediction|monitoring|recovery)|detect.{0,18}failur',
    '逆动力学': r'inverse dynamics|infer.{0,18}actions? from',
    '强化学习后训练': r'rl post training|reinforcement learning post training|reinforcement fine tuning|rl fine tuning',
    '长时任务': r'long horizon|long term task|multi stage task',
    '几何条件': r'geometric (?:prior|condition|supervision)|3d (?:geometric|geometry|grounding|representation)',
    '接触力控制': r'force (?:control|feedback|sensing)|contact force|force torque|compliance control',
}
BENCH = ('LIBERO-Plus', 'LIBERO', 'RoboTwin', 'RMBench', 'CALVIN', 'Ego-Exo4D', 'Ego4D',
         'Meta-World', 'DROID', 'BridgeData', 'Open X-Embodiment', 'RLBench', 'ManiSkill',
         'SimplerEnv', 'RoboCasa', 'PushT', 'Habitat', 'R2R', 'nuScenes', 'Waymo', 'BEHAVIOR-1K')


def normalize(s):
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def classify(title, abstract):
    """Return route hypotheses with abstract support, even for an untitled variant."""
    if not abstract:
        return [], [], [], [], ''
    a, t = normalize(abstract), normalize(title)
    settings = [k for k, pat in SETTINGS.items() if re.search(pat, a)]
    aspects = [k for k, pat in ASPECTS.items() if re.search(pat, a)]
    ben = [b for b in BENCH if re.search(r'\b' + normalize(b) + (r'(?! plus)' if b == 'LIBERO' else '') + r'\b', a)]
    routes = []

    def add(name, condition):
        if condition:
            routes.append(name)

    def has(*keys):
        return any(k in aspects or k in settings for k in keys)

    world = re.search(r'world model|world action|\bwams?\b|\bjepa\b|world state action', a)
    robot = has('机器人操作', '具身导航', '人形运动', '足式移动', '灵巧手', '具身策略')
    planning = re.search(r'planning|planner|model predictive control|goal reaching', a)
    wam = re.search(r'world action|\bwams?\b|world state action|world to action', a + ' ' + t)
    vla = re.search(r'\bvlas?\b|vision language action', a)
    if world and (robot or (planning and not has('语言智能体', '自动驾驶'))):
        assessing = has('策略评测') and re.search(r'evaluat|fidel|benchmark|agreement|faithful|misjudge', t)
        add('策略评测与失效诊断', assessing)
        if not assessing:
            add('模拟与反事实检验', (has('动作条件预测') or re.search(r'forward dynamics|forward prediction', a))
                and re.search(r'video|simulat|frames|visual observation|image generation', a) and not planning)
            add('潜空间动力学', has('潜空间预测') and planning and not wam)
            add('闭环规划与搜索', planning and re.search(r'optimiza|planner|search|replann|mpc|cost function|trajectory optim', a))
    if robot and (wam or (world and has('联合建模', '视动空间编码', '策略蒸馏'))):
        add('视频与动作联合生成', has('联合建模') and re.search('video|frame|observation', a))
        add('动作的视觉编码', has('视动空间编码'))
        add('未来特征与动作预测', has('潜空间预测') and re.search(r'future|foresight|predictive representation', a)
            and re.search('action|polic', a) and not has('策略评测'))
        add('训练期教师与蒸馏', has('策略蒸馏') and re.search('teacher|student|distillation', a))
        add('策略的历史状态', has('记忆与消歧'))
    if robot and has('记忆与消歧') and re.search(r'memor|history|historical|persistent', a):
        add('导航轨迹与空间线索', has('具身导航'))
        add('操作中的状态保持', has('机器人操作', '灵巧手') and not has('具身导航'))
    if vla and robot:
        add('视觉令牌筛选', has('视觉令牌压缩'))
        add('动作采样加速', has('少步生成') and re.search(r'inference|latency|fast|efficient', a))
        add('执行节奏与反馈', has('异步控制') and re.search(r'delay|latency|real time|asynchronous|frequency', a))
    sentences = re.split(r'(?<=[.?!])\s+(?=[A-Z])', abstract)

    def strength(sentence):
        words = normalize(sentence)
        cues = len([k for k in aspects if re.search(ASPECTS[k], words)])
        return (2 * bool(re.search(r'\b(?:we|our|introduces?|proposes?|presents?)\b', words))
                + min(cues, 3) - 2 * bool(re.search('existing|previous|prior work', words)))
    return settings, aspects, ben, routes, max(sentences, key=strength)


STOP = set("""the for that are was and from this these those how with can have has into than but their when using
our more across not such under through both only which other also one given used use achieve new out its without
where while over most two between existing they each recent show first propose present introduce paper work based
approach framework method model system results data performance achieves baseline training train trained learning
task benchmark real world robot robotic action vision language agent agents policy policies control manipulation
experiment extensive challenge problem evaluation representation generation image video large scale transformer
network deep foundation general different state art well current multiple enables better demonstrate high
significant significantly improve improves improvement compared prior previous open source code available project
https github com research novel dataset however often setting design provide address test""".split())


def keywords(s):
    words = [w[:-1] if w.endswith('s') and not w.endswith(('ss', 'us', 'is')) and len(w) > 4 else w
             for w in normalize(s).split() if len(w) > 2 and not w.isdigit()]
    return [w for w in words if w not in STOP]


def features(p):
    settings, aspects, benchmarks, routes, quote = classify(p.title, p.abstract)
    terms = Counter(keywords(p.title) * 3 + keywords(p.abstract))
    return dict(settings=settings, aspects=aspects, benchmarks=benchmarks, routes=routes,
                terms=dict(terms.most_common(90)), quote=quote)
